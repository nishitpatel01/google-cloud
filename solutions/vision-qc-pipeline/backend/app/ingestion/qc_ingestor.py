"""Sandboxed BYO Image, qc_rules.yaml, SOP/Spec & Batch CSV Ingestor for STR-10.

Enforces:
  - Strict filename sanitization (rejects path traversal, separators, null bytes, disallowed extensions)
  - Size caps (max_upload_bytes image/spec, 1 MiB YAML, 5 MiB CSV) and row/page caps (<=200 rows, <=100 PDF pages)
  - Magic-byte checks (PNG/JPEG/WEBP + extension match for images; %PDF- for PDFs)
  - Pre-storage image quality check via pure PyMuPDF (zero Pillow/OpenCV)
  - Hard HTTP 400 rejection of allow_critical_auto_pass: true in qc_rules.yaml
  - CSV formula-injection neutralization (=, +, -, @, tab, CR) on text cells
  - Pre-storage prompt-injection & optional Google Cloud Model Armor v1 screening
  - Cloud DLP (or deterministic offline) PII/badge/secret scrubbing
  - Optional live BigQuery gemini-embedding-2 (3072-d) indexing via $0 load_table_from_json
"""

from __future__ import annotations

import csv
import io
import logging
import os
import re
import threading
import uuid
from typing import Any

import pymupdf
import yaml
from pydantic import BaseModel, Field

from app.core.config import DEFAULT_EMBEDDING_MODEL, EMBEDDING_DIMENSION, Settings
from app.core.dlp_guard import scrub_text_dlp
from app.core.gcp_clients import GCPClientPool
from app.core.image_quality import assess_image_quality, detect_image_format
from app.core.injection_guard import scan_for_qc_injection
from app.core.models import (
    DefectSeverity,
    DefectTaxonomyItem,
    DLPFinding,
    ImageQualityMetrics,
    QCDispositionState,
    QCScenarioDefinition,
    QualityThresholds,
    SpecChunk,
    utc_now_iso,
)
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)

ALLOWED_IMAGE_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".webp"})
ALLOWED_YAML_EXTENSIONS: frozenset[str] = frozenset({".yaml", ".yml"})
ALLOWED_SPEC_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".md", ".txt"})
ALLOWED_CSV_EXTENSIONS: frozenset[str] = frozenset({".csv"})

_EXT_TO_FORMAT: dict[str, str] = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
}

MAX_YAML_BYTES = 1024 * 1024
MAX_CSV_BYTES = 5 * 1024 * 1024
MAX_CSV_ROWS = 200
MAX_PDF_PAGES = 100
MAX_CHUNKS_PER_UPLOAD = 25
MAX_CACHED_IMAGES = 40
TARGET_CHUNK_CHARS = 1200
CHUNK_OVERLAP_CHARS = 160

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_CODE_SANITIZE_RE = re.compile(r"[^A-Za-z0-9:._-]+")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")


class UploadValidationError(ValueError):
    """Raised on unsupported extensions, traversal names, magic-byte mismatch, or rule violations (HTTP 400)."""


class UploadTooLargeError(ValueError):
    """Raised when an uploaded payload exceeds allowed size limits (HTTP 413)."""


class IngestInjectionBlockedError(PermissionError):
    """Raised when an uploaded payload triggers prompt-injection or Model Armor blocking (HTTP 422)."""

    def __init__(self, message: str, *, matched_patterns: list[str] | None = None, excerpt: str = "") -> None:
        super().__init__(message)
        self.matched_patterns = matched_patterns or []
        self.excerpt = excerpt


class ImageIngestReport(BaseModel):
    pack_id: str
    scenario_id: str
    asset_key: str
    filename: str
    mime_type: str
    size_bytes: int
    quality_metrics: ImageQualityMetrics
    dlp_mode: str = "offline_fallback"
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    model_armor_state: str = "NOT_CONFIGURED"
    ingested_at: str = Field(default_factory=utc_now_iso)


class QCRulesIngestReport(BaseModel):
    pack_id: str
    filename: str
    allow_critical_auto_pass: bool = False
    confidence_threshold: float
    aql_minor_limit: int
    taxonomy_upserted: int = 0
    thresholds_updated: bool = False
    model_armor_state: str = "NOT_CONFIGURED"
    applied: bool = True
    ingested_at: str = Field(default_factory=utc_now_iso)


class SpecIngestReport(BaseModel):
    pack_id: str
    filename: str
    size_bytes: int
    chunks_added: int
    citations: list[str] = Field(default_factory=list)
    chunk_ids: list[str] = Field(default_factory=list)
    dlp_mode: str = "offline_fallback"
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    model_armor_state: str = "NOT_CONFIGURED"
    indexed_in_bigquery: bool = False
    index_mode: str = "local_pack_registry"
    preview_scrubbed: str = ""
    ingested_at: str = Field(default_factory=utc_now_iso)


class CSVBatchIngestReport(BaseModel):
    pack_id: str
    filename: str
    size_bytes: int
    rows_ingested: int
    formula_cells_neutralized: int = 0
    dlp_mode: str = "offline_fallback"
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    model_armor_state: str = "NOT_CONFIGURED"
    scenario_ids: list[str] = Field(default_factory=list)
    ingested_at: str = Field(default_factory=utc_now_iso)


def sanitize_filename(filename: str, *, allowed_extensions: frozenset[str]) -> tuple[str, str]:
    raw = (filename or "").strip()
    if not raw or "\x00" in raw:
        raise UploadValidationError("Missing or invalid upload filename.")
    if "/" in raw or "\\" in raw or ".." in raw:
        raise UploadValidationError(f"Path traversal or directory separator rejected in filename: {raw!r}")
    safe_name = os.path.basename(raw)
    if not safe_name or safe_name != raw:
        raise UploadValidationError(f"Invalid upload filename: {raw!r}")
    _, ext = os.path.splitext(safe_name.lower())
    if ext not in allowed_extensions:
        allowed_str = ", ".join(sorted(allowed_extensions))
        raise UploadValidationError(f"Unsupported file extension {ext or '(none)'!r}; allowed: {allowed_str}.")
    return safe_name, ext


def neutralize_csv_text(value: str | None) -> tuple[str, bool]:
    """Neutralize CSV formula-injection payloads (=, +, -, @, tab, CR) on text cells."""
    raw = (value or "").strip()
    if not raw:
        return "", False
    if raw[0] in _FORMULA_PREFIXES:
        return "'" + raw, True
    return raw, False


def chunk_text(text: str, *, target_chars: int = TARGET_CHUNK_CHARS, overlap: int = CHUNK_OVERLAP_CHARS) -> list[str]:
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return []
    if len(cleaned) <= target_chars:
        return [cleaned]
    chunks: list[str] = []
    start = 0
    step = max(120, target_chars - overlap)
    while start < len(cleaned) and len(chunks) < MAX_CHUNKS_PER_UPLOAD:
        end = min(len(cleaned), start + target_chars)
        chunks.append(cleaned[start:end].strip())
        if end >= len(cleaned):
            break
        start += step
    return chunks


class BYOQCIngestor:
    """Validates, screens, scrubs, and ingests customer-supplied QC images, rules, specs, and batch CSVs."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients
        self._lock = threading.Lock()
        # (pack_id, asset_key) -> (bytes, mime_type) bounded to MAX_CACHED_IMAGES
        self._uploaded_images: dict[tuple[str, str], tuple[bytes, str]] = {}

    def get_uploaded_image(self, pack_id: str, asset_key: str) -> tuple[bytes, str] | None:
        with self._lock:
            return self._uploaded_images.get((pack_id, asset_key))

    def _store_uploaded_image(self, pack_id: str, asset_key: str, data: bytes, mime_type: str) -> None:
        with self._lock:
            if len(self._uploaded_images) >= MAX_CACHED_IMAGES:
                oldest = next(iter(self._uploaded_images.keys()))
                self._uploaded_images.pop(oldest, None)
            self._uploaded_images[(pack_id, asset_key)] = (data, mime_type)

    def _screen_text(
        self,
        text: str,
        *,
        source: str,
        use_live: bool,
    ) -> str:
        if not text.strip():
            return "NOT_CONFIGURED"
        inj = scan_for_qc_injection(
            operator_note=text if source == "operator_note" else "",
            uploaded_text=text if source != "operator_note" else "",
        )
        if inj.detected:
            raise IngestInjectionBlockedError(
                f"Upload blocked by deterministic prompt-injection guard ({', '.join(inj.matched_patterns[:3])}).",
                matched_patterns=inj.matched_patterns,
                excerpt=inj.excerpt,
            )
        if use_live and self.settings.model_armor_configured:
            try:
                verdict = screen_with_model_armor(
                    settings=self.settings,
                    text=text,
                    mode="user_prompt",
                    raise_on_block=True,
                )
                return verdict.match_state
            except PromptBlockedError as exc:
                raise IngestInjectionBlockedError(str(exc), matched_patterns=["model_armor"]) from exc
            except Exception as exc:
                logger.warning("Model Armor ingest check skipped (non-fatal): %s", exc)
                return "UNAVAILABLE"
        return "NOT_CONFIGURED"

    def ingest_image(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        title: str = "",
        lot_id: str = "",
        line_id: str = "",
        operator_note: str = "",
        inspector_prompt: str = "",
        use_live: bool = False,
    ) -> ImageIngestReport:
        pack = self.registry.get_pack(pack_id)
        safe_name, ext = sanitize_filename(filename, allowed_extensions=ALLOWED_IMAGE_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded image is empty.")
        if len(data) > self.settings.max_upload_bytes:
            raise UploadTooLargeError(
                f"Image exceeds max size of {self.settings.max_upload_bytes // (1024 * 1024)} MiB."
            )

        try:
            detected_fmt, mime_type = detect_image_format(data)
        except ValueError as exc:
            raise UploadValidationError(str(exc)) from exc
        if _EXT_TO_FORMAT.get(ext) != detected_fmt:
            raise UploadValidationError(
                f"Image extension {ext!r} does not match detected magic-byte format {detected_fmt!r}."
            )

        try:
            quality = assess_image_quality(data, thresholds=pack.quality_thresholds)
        except ValueError as exc:
            raise UploadValidationError(f"Unable to decode image frame: {exc}") from exc

        combined_meta = f"{title}\n{operator_note}\n{inspector_prompt}".strip()
        ma_state = self._screen_text(combined_meta, source="operator_note", use_live=use_live)
        scrubbed_note, dlp_n, dlp_mode = scrub_text_dlp(
            operator_note,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=use_live and self.settings.live_capable and bool(operator_note.strip()),
        )
        scrubbed_prompt, dlp_p, _ = scrub_text_dlp(
            inspector_prompt,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=use_live and self.settings.live_capable and bool(inspector_prompt.strip()),
        )

        short_id = uuid.uuid4().hex[:8]
        scenario_id = f"byo_{short_id}"
        asset_key = f"uploads/{scenario_id}{ext}"
        self._store_uploaded_image(pack_id, asset_key, data, mime_type)

        sc = QCScenarioDefinition(
            scenario_id=scenario_id,
            title=(title.strip() or f"BYO Upload · {safe_name}")[:180],
            priority="URGENT" if not quality.passed else "STANDARD",
            lot_id=(lot_id.strip() or f"BYO-LOT-{short_id.upper()}")[:64],
            line_id=(line_id.strip() or "BYO-STATION")[:64],
            image_asset=asset_key,
            operator_note=scrubbed_note[:2000],
            inspector_prompt=(scrubbed_prompt or f"Inspect uploaded frame {safe_name} against {pack.title} rules.")[:1000],
            expected_state=(
                QCDispositionState.IMAGE_QUALITY_REJECTED if not quality.passed else QCDispositionState.NEEDS_SUPERVISOR_REVIEW
            ),
            expected_facings=8 if pack_id == "retail_shelf_planogram" else 0,
            description=f"Customer-uploaded inspection frame ({safe_name}, {quality.width}x{quality.height}).",
        )
        self.registry.upsert_scenario(pack_id, sc)

        return ImageIngestReport(
            pack_id=pack_id,
            scenario_id=scenario_id,
            asset_key=asset_key,
            filename=safe_name,
            mime_type=mime_type,
            size_bytes=len(data),
            quality_metrics=quality,
            dlp_mode=dlp_mode,
            dlp_findings=dlp_n + dlp_p,
            model_armor_state=ma_state,
        )

    def ingest_qc_rules(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        use_live: bool = False,
    ) -> QCRulesIngestReport:
        pack = self.registry.get_pack(pack_id)
        safe_name, _ = sanitize_filename(filename, allowed_extensions=ALLOWED_YAML_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded qc_rules.yaml is empty.")
        if len(data) > MAX_YAML_BYTES:
            raise UploadTooLargeError("qc_rules.yaml exceeds 1 MiB limit.")

        try:
            text = data.decode("utf-8")
            raw = yaml.safe_load(text)
        except Exception as exc:
            raise UploadValidationError(f"Malformed UTF-8 or YAML in {safe_name}: {exc}") from exc

        if not isinstance(raw, dict):
            raise UploadValidationError("qc_rules.yaml must contain a top-level YAML mapping.")

        # Hard fail-closed policy: allow_critical_auto_pass=true (bool or truthy string/int) MUST return HTTP 400.
        raw_allow = raw.get("allow_critical_auto_pass")
        if raw_allow is True or raw_allow == 1 or (isinstance(raw_allow, str) and raw_allow.strip().lower() in ("true", "yes", "1")):
            raise UploadValidationError(
                "allow_critical_auto_pass=true is prohibited by deterministic QC safety policy."
            )

        ma_state = self._screen_text(text, source="uploaded_file", use_live=use_live)

        new_conf = pack.confidence_threshold
        if "confidence_threshold" in raw:
            try:
                val = float(raw["confidence_threshold"])
            except (TypeError, ValueError) as exc:
                raise UploadValidationError("confidence_threshold must be a number in [0.50, 0.99].") from exc
            if not (0.50 <= val <= 0.99):
                raise UploadValidationError("confidence_threshold must be between 0.50 and 0.99.")
            new_conf = round(val, 2)

        new_aql = pack.aql_minor_limit
        if "aql_minor_limit" in raw:
            try:
                val_i = int(raw["aql_minor_limit"])
            except (TypeError, ValueError) as exc:
                raise UploadValidationError("aql_minor_limit must be an integer in [0, 50].") from exc
            if not (0 <= val_i <= 50):
                raise UploadValidationError("aql_minor_limit must be between 0 and 50.")
            new_aql = val_i

        thresholds_updated = False
        if "quality_thresholds" in raw:
            if not isinstance(raw["quality_thresholds"], dict):
                raise UploadValidationError("quality_thresholds must be a YAML mapping.")
            merged_th = {**pack.quality_thresholds.model_dump(), **raw["quality_thresholds"]}
            try:
                validated_th = QualityThresholds.model_validate(merged_th)
            except Exception as exc:
                raise UploadValidationError(f"Invalid quality_thresholds: {exc}") from exc
            self.registry.update_quality_thresholds(pack_id, validated_th)
            thresholds_updated = True

        taxonomy_items: list[DefectTaxonomyItem] = []
        if "defect_taxonomy" in raw:
            if not isinstance(raw["defect_taxonomy"], list):
                raise UploadValidationError("defect_taxonomy must be a YAML list.")
            for entry in raw["defect_taxonomy"][:50]:
                if not isinstance(entry, dict):
                    raise UploadValidationError("Each defect_taxonomy entry must be a mapping.")
                try:
                    sev_raw = str(entry.get("default_severity") or "MINOR").strip().upper()
                    item = DefectTaxonomyItem(
                        defect_code=str(entry.get("defect_code") or "").strip().upper(),
                        name=str(entry.get("name") or "").strip(),
                        default_severity=DefectSeverity(sev_raw),
                        description=str(entry.get("description") or "").strip(),
                        recommended_action=str(entry.get("recommended_action") or "").strip(),
                        standard_citation=str(entry.get("standard_citation") or "").strip(),
                    )
                except Exception as exc:
                    raise UploadValidationError(f"Invalid defect_taxonomy entry: {exc}") from exc
                taxonomy_items.append(item)

        pack.confidence_threshold = new_conf
        pack.aql_minor_limit = new_aql
        upserted = self.registry.upsert_taxonomy(pack_id, taxonomy_items) if taxonomy_items else 0

        return QCRulesIngestReport(
            pack_id=pack_id,
            filename=safe_name,
            allow_critical_auto_pass=False,
            confidence_threshold=new_conf,
            aql_minor_limit=new_aql,
            taxonomy_upserted=upserted,
            thresholds_updated=thresholds_updated,
            model_armor_state=ma_state,
        )

    def ingest_spec(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        citation_prefix: str = "BYO:SOP",
        use_live: bool = False,
    ) -> SpecIngestReport:
        self.registry.get_pack(pack_id)
        safe_name, ext = sanitize_filename(filename, allowed_extensions=ALLOWED_SPEC_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded spec document is empty.")
        if len(data) > self.settings.max_upload_bytes:
            raise UploadTooLargeError(
                f"Spec file exceeds max size of {self.settings.max_upload_bytes // (1024 * 1024)} MiB."
            )

        if ext == ".pdf":
            if not data.startswith(b"%PDF-"):
                raise UploadValidationError("PDF upload failed %PDF- magic-byte check.")
            try:
                doc = pymupdf.open(stream=data, filetype="pdf")
                if doc.page_count > MAX_PDF_PAGES:
                    doc.close()
                    raise UploadValidationError(f"PDF exceeds maximum {MAX_PDF_PAGES} pages.")
                raw_text = "\n".join(page.get_text("text") for page in doc)
                doc.close()
            except UploadValidationError:
                raise
            except Exception as exc:
                raise UploadValidationError(f"Unable to extract text from PDF {safe_name}: {exc}") from exc
        else:
            try:
                raw_text = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise UploadValidationError(f"Spec file {safe_name} must be valid UTF-8.") from exc

        if not raw_text.strip():
            raise UploadValidationError(f"No readable text extracted from {safe_name}.")

        ma_state = self._screen_text(raw_text, source="uploaded_file", use_live=use_live)
        scrubbed, dlp_findings, dlp_mode = scrub_text_dlp(
            raw_text,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=use_live and self.settings.live_capable,
        )

        prefix = _CODE_SANITIZE_RE.sub("-", (citation_prefix or "BYO:SOP").strip().upper()).strip("-") or "BYO:SOP"
        if ":" not in prefix:
            prefix = f"BYO:{prefix}"
        stem = _CODE_SANITIZE_RE.sub("-", os.path.splitext(safe_name)[0].upper()).strip("-")[:24] or "DOC"

        pieces = chunk_text(scrubbed)
        new_chunks: list[SpecChunk] = []
        for idx, piece in enumerate(pieces, start=1):
            cid = f"byo_{uuid.uuid4().hex[:8]}_{idx}"
            cite = f"{prefix}-{stem}-{idx}"[:64]
            chunk = SpecChunk(
                chunk_id=cid,
                pack_id=pack_id,
                citation_code=cite,
                title=f"BYO Spec · {safe_name} (Part {idx})",
                source_url="",
                provenance="BYO_UPLOAD",
                content=piece,
            )
            self.registry.add_spec_chunk(pack_id, chunk)
            new_chunks.append(chunk)

        indexed_bq = False
        if use_live and self.settings.live_capable and new_chunks:
            try:
                from google.cloud import bigquery
                from google.genai import types

                genai_client = self.clients.genai(location="global")
                now_ts = utc_now_iso()
                rows: list[dict[str, Any]] = []
                for ch in new_chunks:
                    emb_resp = genai_client.models.embed_content(
                        model=DEFAULT_EMBEDDING_MODEL,
                        contents=f"{ch.title}\n{ch.citation_code}\n{ch.content}",
                        config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
                    )
                    rows.append(
                        {
                            "chunk_id": ch.chunk_id,
                            "pack_id": ch.pack_id,
                            "citation_code": ch.citation_code,
                            "title": ch.title,
                            "source_url": "",
                            "provenance": "BYO_UPLOAD",
                            "content": ch.content,
                            "embedding": [float(x) for x in emb_resp.embeddings[0].values],
                            "updated_at": now_ts,
                        }
                    )
                bq = self.clients.bigquery()
                table_fqn = f"{self.settings.gcp_project_id}.{self.settings.bq_dataset}.spec_chunks"
                bq.load_table_from_json(
                    rows,
                    table_fqn,
                    job_config=bigquery.LoadJobConfig(
                        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                        schema=bq.get_table(table_fqn).schema,
                        labels=self.settings.gcp_labels(component="byo_spec_ingest"),
                    ),
                ).result(timeout=30.0)
                indexed_bq = True
            except Exception as exc:
                logger.warning("BYO spec BigQuery indexing skipped (kept in local registry): %s", exc)

        return SpecIngestReport(
            pack_id=pack_id,
            filename=safe_name,
            size_bytes=len(data),
            chunks_added=len(new_chunks),
            citations=[c.citation_code for c in new_chunks],
            chunk_ids=[c.chunk_id for c in new_chunks],
            dlp_mode=dlp_mode,
            dlp_findings=dlp_findings,
            model_armor_state=ma_state,
            indexed_in_bigquery=indexed_bq,
            index_mode="bigquery_and_local" if indexed_bq else "local_pack_registry",
            preview_scrubbed=scrubbed[:280],
        )

    def ingest_batch_csv(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        use_live: bool = False,
    ) -> CSVBatchIngestReport:
        pack = self.registry.get_pack(pack_id)
        safe_name, _ = sanitize_filename(filename, allowed_extensions=ALLOWED_CSV_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded batch CSV is empty.")
        if len(data) > MAX_CSV_BYTES:
            raise UploadTooLargeError("Batch CSV exceeds 5 MiB limit.")

        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError(f"Batch CSV {safe_name} must be valid UTF-8.") from exc

        ma_state = self._screen_text(text, source="uploaded_file", use_live=use_live)
        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            raise UploadValidationError("Batch CSV is missing a header row.")

        default_asset = pack.scenarios[0].image_asset if pack.scenarios else ""
        if not default_asset:
            raise UploadValidationError(f"Pack {pack_id} has no default image asset for CSV batch rows.")

        rows_raw = list(reader)
        if not rows_raw:
            raise UploadValidationError("Batch CSV contains 0 data rows.")
        if len(rows_raw) > MAX_CSV_ROWS:
            raise UploadValidationError(f"Batch CSV exceeds maximum {MAX_CSV_ROWS} rows.")

        formula_count = 0
        all_dlp: list[DLPFinding] = []
        dlp_mode = "offline_fallback"
        scenario_ids: list[str] = []

        for idx, row in enumerate(rows_raw, start=1):
            raw_id = (row.get("scenario_id") or f"csv_{uuid.uuid4().hex[:6]}_{idx}").strip()
            sid = raw_id if _ID_RE.match(raw_id) else f"csv_{uuid.uuid4().hex[:6]}_{idx}"
            title, f1 = neutralize_csv_text(row.get("title") or f"Batch Item {idx}")
            lot_id, f2 = neutralize_csv_text(row.get("lot_id") or f"LOT-CSV-{idx:03d}")
            line_id, f3 = neutralize_csv_text(row.get("line_id") or "LINE-CSV")
            note_raw, f4 = neutralize_csv_text(row.get("operator_note") or "")
            prompt_raw, f5 = neutralize_csv_text(row.get("inspector_prompt") or f"Inspect batch item {lot_id}.")
            formula_count += int(f1) + int(f2) + int(f3) + int(f4) + int(f5)

            note_clean, dlp_n, dm = scrub_text_dlp(
                note_raw,
                project_id=self.settings.gcp_project_id,
                use_cloud_dlp=False,
            )
            dlp_mode = dm
            all_dlp.extend(dlp_n)

            req_asset = (row.get("image_asset") or "").strip()
            asset = default_asset
            if req_asset:
                if self.get_uploaded_image(pack_id, req_asset) is not None:
                    asset = req_asset
                else:
                    try:
                        self.registry.resolve_pack_file(pack_id, req_asset)
                        asset = req_asset
                    except (ValueError, FileNotFoundError) as exc:
                        raise UploadValidationError(
                            f"Row {idx} references invalid/missing image_asset {req_asset!r}."
                        ) from exc

            sc = QCScenarioDefinition(
                scenario_id=sid,
                title=title[:180] if len(title) >= 4 else f"Item {sid}",
                priority="STANDARD",
                lot_id=lot_id[:64],
                line_id=line_id[:64],
                image_asset=asset,
                operator_note=note_clean[:2000],
                inspector_prompt=prompt_raw[:1000],
                expected_state=QCDispositionState.NEEDS_SUPERVISOR_REVIEW,
                expected_facings=8 if pack_id == "retail_shelf_planogram" else 0,
                description=f"Imported from {safe_name} row {idx}.",
            )
            self.registry.upsert_scenario(pack_id, sc)
            scenario_ids.append(sid)

        return CSVBatchIngestReport(
            pack_id=pack_id,
            filename=safe_name,
            size_bytes=len(data),
            rows_ingested=len(scenario_ids),
            formula_cells_neutralized=formula_count,
            dlp_mode=dlp_mode,
            dlp_findings=all_dlp,
            model_armor_state=ma_state,
            scenario_ids=scenario_ids,
        )
