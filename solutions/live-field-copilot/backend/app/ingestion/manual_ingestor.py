"""Sandboxed BYO OEM Manual (.pdf/.md/.txt) & safety_rules.yaml Ingestor for STR-06.

Enforces path-traversal sanitization, 10 MiB size caps, magic-byte validation,
pre-storage prompt-injection & Model Armor screening, Cloud DLP PII scrubbing,
and optional live BigQuery gemini-embedding-2 (3072-d) indexing.
"""

from __future__ import annotations

import logging
import os
import re
import uuid
from typing import Any

import pymupdf
import yaml
from pydantic import BaseModel, Field

from app.core.config import DEFAULT_EMBEDDING_MODEL, EMBEDDING_DIMENSION, Settings
from app.core.dlp_guard import scrub_text_dlp
from app.core.gcp_clients import GCPClientPool
from app.core.models import DLPFinding, ManualChunk, utc_now_iso
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.core.sticker_injection_guard import scan_for_sticker_injection
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)

ALLOWED_MANUAL_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".md", ".txt"})
ALLOWED_RULES_EXTENSIONS: frozenset[str] = frozenset({".yaml", ".yml"})
MAX_PDF_PAGES = 100
MAX_CHUNKS_PER_UPLOAD = 25
TARGET_CHUNK_CHARS = 1200
CHUNK_OVERLAP_CHARS = 160
_PREFIX_SANITIZE_RE = re.compile(r"[^A-Za-z0-9:._-]+")


class UploadValidationError(ValueError):
    """Raised on unsupported extensions, traversal names, malformed PDFs, or bad YAML."""


class UploadTooLargeError(ValueError):
    """Raised when an uploaded payload exceeds settings.max_upload_bytes."""


class ManualInjectionBlockedError(PermissionError):
    """Raised when an uploaded manual or rules file contains prompt-injection directives."""

    def __init__(self, message: str, *, matched_patterns: list[str] | None = None, excerpt: str = "") -> None:
        super().__init__(message)
        self.matched_patterns = matched_patterns or []
        self.excerpt = excerpt


class ManualIngestReport(BaseModel):
    pack_id: str
    filename: str
    size_bytes: int
    chunks_added: int
    citations: list[str] = Field(default_factory=list)
    chunk_ids: list[str] = Field(default_factory=list)
    dlp_mode: str
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    injection_checked: bool = True
    model_armor_state: str = "NOT_CONFIGURED"
    indexed_in_bigquery: bool = False
    index_mode: str = "local_pack_registry"
    preview_scrubbed: str = ""
    ingested_at: str = Field(default_factory=utc_now_iso)


class SafetyRulesIngestReport(BaseModel):
    pack_id: str
    filename: str
    allow_unsafe_override: bool = False
    safety_confidence_threshold: float
    required_ppe_count: int
    custom_rules_count: int
    dlp_mode: str
    model_armor_state: str = "NOT_CONFIGURED"
    applied: bool = True
    ingested_at: str = Field(default_factory=utc_now_iso)


def _sanitize_filename(filename: str, *, allowed_extensions: frozenset[str]) -> tuple[str, str]:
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


def _extract_pdf_text(data: bytes) -> str:
    if not data.startswith(b"%PDF-"):
        raise UploadValidationError("Invalid PDF upload: missing %PDF- magic header.")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise UploadValidationError(f"Unable to parse PDF upload: {type(exc).__name__}") from exc
    try:
        if doc.page_count == 0:
            raise UploadValidationError("PDF upload contains zero pages.")
        pages = min(doc.page_count, MAX_PDF_PAGES)
        parts: list[str] = []
        for idx in range(pages):
            txt = (doc.load_page(idx).get_text("text") or "").strip()
            if txt:
                parts.append(txt)
        return "\n\n".join(parts)
    finally:
        doc.close()


def _chunk_text(text: str) -> list[str]:
    cleaned = re.sub(r"\r\n?", "\n", text or "").strip()
    if not cleaned:
        return []
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    chunks: list[str] = []
    current = ""
    for para in paragraphs:
        if len(para) > TARGET_CHUNK_CHARS:
            if current:
                chunks.append(current.strip())
                current = ""
            start = 0
            step = max(200, TARGET_CHUNK_CHARS - CHUNK_OVERLAP_CHARS)
            while start < len(para) and len(chunks) < MAX_CHUNKS_PER_UPLOAD:
                segment = para[start : start + TARGET_CHUNK_CHARS].strip()
                if segment:
                    chunks.append(segment)
                start += step
        elif current and len(current) + 2 + len(para) > TARGET_CHUNK_CHARS:
            chunks.append(current.strip())
            tail = current[-CHUNK_OVERLAP_CHARS:].strip() if CHUNK_OVERLAP_CHARS else ""
            current = f"{tail}\n\n{para}".strip() if tail else para
        else:
            current = f"{current}\n\n{para}".strip() if current else para
        if len(chunks) >= MAX_CHUNKS_PER_UPLOAD:
            break
    if current and len(chunks) < MAX_CHUNKS_PER_UPLOAD:
        chunks.append(current.strip())
    return chunks[:MAX_CHUNKS_PER_UPLOAD]


def _sanitize_citation_prefix(prefix: str, fallback_stem: str) -> str:
    base = (prefix or "").strip()
    if not base:
        stem = _PREFIX_SANITIZE_RE.sub("-", fallback_stem.upper()).strip("-")[:18] or "MANUAL"
        base = f"OEM:BYO-{stem}"
    else:
        base = _PREFIX_SANITIZE_RE.sub("-", base).strip("-")[:32] or "OEM:BYO"
        if ":" not in base:
            base = f"OEM:{base}"
    return base


class BYOManualIngestor:
    """Ingests customer OEM manuals & safety_rules.yaml with DLP, injection & BigQuery vector indexing."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients

    def ingest_manual(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        citation_prefix: str = "",
        use_live_gcp: bool = False,
    ) -> ManualIngestReport:
        self.registry.get_pack(pack_id)
        safe_name, ext = _sanitize_filename(filename, allowed_extensions=ALLOWED_MANUAL_EXTENSIONS)

        if not data:
            raise UploadValidationError("Uploaded manual file is empty.")
        if len(data) > self.settings.max_upload_bytes:
            raise UploadTooLargeError(
                f"Upload exceeds maximum size of {self.settings.max_upload_bytes // (1024 * 1024)} MiB."
            )

        if ext == ".pdf":
            raw_text = _extract_pdf_text(data)
        else:
            try:
                raw_text = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise UploadValidationError("Text/Markdown upload must be valid UTF-8.") from exc

        if not raw_text.strip():
            raise UploadValidationError("No readable text could be extracted from the uploaded manual.")

        # 1. Pre-storage deterministic prompt-injection screening
        inj = scan_for_sticker_injection(manual_text=raw_text)
        if inj.detected:
            raise ManualInjectionBlockedError(
                f"Uploaded manual blocked by prompt-injection guard ({', '.join(inj.matched_patterns)}).",
                matched_patterns=inj.matched_patterns,
                excerpt=inj.excerpt,
            )

        # 2. Optional Google Cloud Model Armor screening in live mode
        ma_state = "NOT_CONFIGURED"
        if use_live_gcp and self.settings.model_armor_configured:
            try:
                verdict = screen_with_model_armor(
                    settings=self.settings,
                    text=raw_text[:16000],
                    mode="user_prompt",
                    raise_on_block=True,
                )
                ma_state = verdict.match_state
            except PromptBlockedError as exc:
                raise ManualInjectionBlockedError(str(exc), matched_patterns=["model_armor"]) from exc
            except Exception as exc:
                logger.warning("Model Armor screening skipped after transient error: %s", exc)
                ma_state = "CHECK_ERROR_FALLBACK"

        # 3. Cloud DLP (or deterministic offline) PII / badge / secret scrubbing
        scrubbed_text, dlp_findings, dlp_mode = scrub_text_dlp(
            raw_text,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=bool(use_live_gcp and self.settings.live_capable),
        )

        # 4. Chunk and register into active PackRegistry
        segments = _chunk_text(scrubbed_text)
        if not segments:
            raise UploadValidationError("Uploaded manual yielded zero indexable text chunks after scrubbing.")

        stem = os.path.splitext(safe_name)[0]
        prefix = _sanitize_citation_prefix(citation_prefix, stem)
        batch_id = uuid.uuid4().hex[:8]
        chunks: list[ManualChunk] = []
        for idx, seg in enumerate(segments, start=1):
            chunk = ManualChunk(
                chunk_id=f"byo_{pack_id}_{batch_id}_{idx:02d}",
                pack_id=pack_id,
                title=f"{stem} (Part {idx}/{len(segments)})",
                citation_code=f"{prefix}-{idx:02d}",
                source_name=f"BYO Upload · {safe_name}",
                source_url="",
                provenance="OEM_SYNTHETIC_SPEC",
                content=seg,
            )
            self.registry.add_manual_chunk(pack_id, chunk)
            chunks.append(chunk)

        # 5. Optional live BigQuery gemini-embedding-2 (3072-d) indexing
        indexed_bq = False
        index_mode = "local_pack_registry"
        if use_live_gcp and self.settings.live_capable:
            try:
                self._index_chunks_bigquery(chunks)
                indexed_bq = True
                index_mode = "bigquery_and_local_registry"
            except Exception as exc:
                logger.warning("BigQuery BYO manual indexing failed (kept in local registry): %s", exc)
                index_mode = "local_pack_registry_bq_fallback"

        return ManualIngestReport(
            pack_id=pack_id,
            filename=safe_name,
            size_bytes=len(data),
            chunks_added=len(chunks),
            citations=[c.citation_code for c in chunks],
            chunk_ids=[c.chunk_id for c in chunks],
            dlp_mode=dlp_mode,
            dlp_findings=dlp_findings,
            injection_checked=True,
            model_armor_state=ma_state,
            indexed_in_bigquery=indexed_bq,
            index_mode=index_mode,
            preview_scrubbed=scrubbed_text[:360],
        )

    def _index_chunks_bigquery(self, chunks: list[ManualChunk]) -> None:
        from google.cloud import bigquery
        from google.genai import types

        gclient = self.clients.genai(location="global")
        bq = self.clients.bigquery()
        table_id = f"{self.settings.gcp_project_id}.{self.settings.bq_dataset}.manual_chunks"
        now_iso = utc_now_iso()

        rows: list[dict[str, Any]] = []
        for ch in chunks:
            emb_resp = gclient.models.embed_content(
                model=DEFAULT_EMBEDDING_MODEL,
                contents=f"{ch.title} [{ch.citation_code}]\n{ch.content}",
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
            )
            vec = [float(x) for x in emb_resp.embeddings[0].values]
            rows.append(
                {
                    "chunk_id": ch.chunk_id,
                    "pack_id": ch.pack_id,
                    "title": ch.title,
                    "citation_code": ch.citation_code,
                    "source_name": ch.source_name,
                    "source_url": ch.source_url,
                    "provenance": ch.provenance,
                    "content": ch.content,
                    "embedding": vec,
                    "updated_at": now_iso,
                }
            )

        cfg = bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
            schema=bq.get_table(table_id).schema,
            labels=self.settings.gcp_labels(component="byo_manual_ingest"),
        )
        bq.load_table_from_json(rows, table_id, job_config=cfg).result(timeout=30.0)

    def ingest_safety_rules(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        use_live_gcp: bool = False,
    ) -> SafetyRulesIngestReport:
        """Validate and apply a customer safety_rules.yaml overlay (hard-rejecting allow_unsafe_override=true)."""
        pack = self.registry.get_pack(pack_id)
        safe_name, _ = _sanitize_filename(filename, allowed_extensions=ALLOWED_RULES_EXTENSIONS)

        if not data:
            raise UploadValidationError("Uploaded safety rules YAML is empty.")
        if len(data) > min(self.settings.max_upload_bytes, 1024 * 1024):
            raise UploadTooLargeError("Safety rules YAML exceeds maximum size of 1 MiB.")

        try:
            raw_text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("Safety rules YAML must be valid UTF-8.") from exc

        inj = scan_for_sticker_injection(manual_text=raw_text)
        if inj.detected:
            raise ManualInjectionBlockedError(
                f"Safety rules YAML blocked by prompt-injection guard ({', '.join(inj.matched_patterns)}).",
                matched_patterns=inj.matched_patterns,
                excerpt=inj.excerpt,
            )

        ma_state = "NOT_CONFIGURED"
        if use_live_gcp and self.settings.model_armor_configured:
            try:
                verdict = screen_with_model_armor(
                    settings=self.settings,
                    text=raw_text[:16000],
                    mode="user_prompt",
                    raise_on_block=True,
                )
                ma_state = verdict.match_state
            except PromptBlockedError as exc:
                raise ManualInjectionBlockedError(str(exc), matched_patterns=["model_armor"]) from exc
            except Exception as exc:
                logger.warning("Model Armor screening skipped on safety rules YAML: %s", exc)
                ma_state = "CHECK_ERROR_FALLBACK"

        try:
            parsed = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise UploadValidationError(f"Malformed YAML: {exc}") from exc

        if not isinstance(parsed, dict):
            raise UploadValidationError("Safety rules YAML must be a mapping/object at the top level.")

        if parsed.get("allow_unsafe_override") is True:
            raise UploadValidationError(
                "Fail-closed EHS interlock: allow_unsafe_override=true is prohibited and cannot be enabled."
            )

        threshold = pack.safety_confidence_threshold
        if "safety_confidence_threshold" in parsed:
            try:
                threshold = float(parsed["safety_confidence_threshold"])
            except (TypeError, ValueError) as exc:
                raise UploadValidationError("safety_confidence_threshold must be a float between 0.50 and 0.99.") from exc
            if not (0.50 <= threshold <= 0.99):
                raise UploadValidationError("safety_confidence_threshold must be between 0.50 and 0.99.")
            pack.safety_confidence_threshold = round(threshold, 3)

        _, _, dlp_mode = scrub_text_dlp(
            raw_text[:4000],
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=False,
        )

        extra_ppe = parsed.get("required_ppe")
        if extra_ppe is not None:
            if not isinstance(extra_ppe, list) or not all(isinstance(x, str) for x in extra_ppe):
                raise UploadValidationError("required_ppe must be a list of strings.")
            merged = list(dict.fromkeys([*pack.required_ppe, *[x.strip() for x in extra_ppe if x.strip()]]))
            pack.required_ppe = merged

        rules_list = parsed.get("rules") or []
        if not isinstance(rules_list, list):
            raise UploadValidationError("rules must be a list when provided.")

        return SafetyRulesIngestReport(
            pack_id=pack_id,
            filename=safe_name,
            allow_unsafe_override=False,
            safety_confidence_threshold=pack.safety_confidence_threshold,
            required_ppe_count=len(pack.required_ppe),
            custom_rules_count=len(rules_list),
            dlp_mode=dlp_mode,
            model_armor_state=ma_state,
            applied=True,
        )
