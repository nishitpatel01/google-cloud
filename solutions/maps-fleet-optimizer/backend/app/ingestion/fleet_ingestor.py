"""Sandboxed BYO Fleet CSV (technicians/stops), dispatch_rules.yaml & SOP Policy Ingestor for STR-07.

Enforces:
  - Strict filename sanitization (rejects path traversal, separators, null bytes, disallowed extensions)
  - Size caps (5 MiB CSV, 1 MiB YAML, 10 MiB policy PDF/MD/TXT) and row caps (<= 200 rows/CSV)
  - CSV formula-injection neutralization (=, +, -, @, tab, CR) on text cells
  - Hard HTTP 400 rejection of allow_constraint_violation: true in dispatch_rules.yaml
  - Pre-storage prompt-injection & optional Google Cloud Model Armor v1 screening
  - Cloud DLP (or deterministic offline) PII/PHI/MRN/CDL scrubbing
  - Optional live BigQuery gemini-embedding-2 (3072-d) indexing for uploaded policy documents
"""

from __future__ import annotations

import csv
import io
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
from app.core.injection_guard import scan_for_dispatch_injection
from app.core.models import (
    DLPFinding,
    PolicyChunk,
    VehicleOrStaff,
    VisitStop,
    utc_now_iso,
)
from app.core.security import PromptBlockedError, screen_with_model_armor
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)

ALLOWED_CSV_EXTENSIONS: frozenset[str] = frozenset({".csv"})
ALLOWED_YAML_EXTENSIONS: frozenset[str] = frozenset({".yaml", ".yml"})
ALLOWED_POLICY_EXTENSIONS: frozenset[str] = frozenset({".pdf", ".md", ".txt"})

MAX_CSV_BYTES = 5 * 1024 * 1024
MAX_YAML_BYTES = 1024 * 1024
MAX_CSV_ROWS = 200
MAX_PDF_PAGES = 100
MAX_CHUNKS_PER_UPLOAD = 25
TARGET_CHUNK_CHARS = 1200
CHUNK_OVERLAP_CHARS = 160

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_PREFIX_SANITIZE_RE = re.compile(r"[^A-Za-z0-9:._-]+")


class UploadValidationError(ValueError):
    """Raised on unsupported extensions, traversal names, malformed CSV/YAML/PDF, or rule violations."""


class UploadTooLargeError(ValueError):
    """Raised when an uploaded payload exceeds allowed size limits."""


class IngestInjectionBlockedError(PermissionError):
    """Raised when an uploaded payload triggers prompt-injection or Model Armor blocking."""

    def __init__(self, message: str, *, matched_patterns: list[str] | None = None, excerpt: str = "") -> None:
        super().__init__(message)
        self.matched_patterns = matched_patterns or []
        self.excerpt = excerpt


class CSVIngestReport(BaseModel):
    pack_id: str
    kind: str
    filename: str
    size_bytes: int
    rows_ingested: int
    formula_cells_neutralized: int = 0
    dlp_mode: str = "offline_fallback"
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    model_armor_state: str = "NOT_CONFIGURED"
    sample_ids: list[str] = Field(default_factory=list)
    ingested_at: str = Field(default_factory=utc_now_iso)


class DispatchRulesIngestReport(BaseModel):
    pack_id: str
    filename: str
    allow_constraint_violation: bool = False
    avg_urban_mph: float
    default_cost_per_mile_usd: float
    default_hourly_rate_usd: float
    policies_added: int = 0
    model_armor_state: str = "NOT_CONFIGURED"
    applied: bool = True
    ingested_at: str = Field(default_factory=utc_now_iso)


class PolicyIngestReport(BaseModel):
    pack_id: str
    filename: str
    size_bytes: int
    chunks_added: int
    citations: list[str] = Field(default_factory=list)
    chunk_ids: list[str] = Field(default_factory=list)
    dlp_mode: str
    dlp_findings: list[DLPFinding] = Field(default_factory=list)
    model_armor_state: str = "NOT_CONFIGURED"
    indexed_in_bigquery: bool = False
    index_mode: str = "local_pack_registry"
    preview_scrubbed: str = ""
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
    if raw[0] in _FORMULA_PREFIXES or (value and value[0] in ("\t", "\r")):
        return f"'{raw}", True
    return raw, False


def _parse_time_min(raw: str | None, *, default: int) -> int:
    txt = (raw or "").strip()
    if not txt:
        return default
    m = _HHMM_RE.match(txt)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 24 and 0 <= mm <= 59):
            raise UploadValidationError(f"Invalid HH:MM time value: {txt!r}")
        return min(1440, hh * 60 + mm)
    try:
        val = int(float(txt))
    except ValueError as exc:
        raise UploadValidationError(f"Invalid time value {txt!r}; use minutes (e.g. 480) or HH:MM.") from exc
    return max(0, min(1440, val))


def _parse_float(raw: str | None, *, field_name: str, default: float | None = None) -> float:
    txt = (raw or "").strip()
    if not txt:
        if default is not None:
            return default
        raise UploadValidationError(f"Missing required numeric field {field_name!r}.")
    try:
        return float(txt)
    except ValueError as exc:
        raise UploadValidationError(f"Invalid numeric value for {field_name!r}: {txt!r}.") from exc


def _parse_skills(raw: str | None) -> tuple[list[str], int]:
    txt, neutralized = neutralize_csv_text(raw)
    if not txt:
        return [], int(neutralized)
    cleaned = txt.lstrip("'") if neutralized else txt
    parts = [p.strip().upper().replace(" ", "_") for p in re.split(r"[|;,]+", cleaned) if p.strip()]
    safe = [re.sub(r"[^A-Z0-9_]", "", p) for p in parts]
    return [s for s in dict.fromkeys(safe) if s], int(neutralized)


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
        parts: list[str] = []
        for idx in range(min(doc.page_count, MAX_PDF_PAGES)):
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
                seg = para[start : start + TARGET_CHUNK_CHARS].strip()
                if seg:
                    chunks.append(seg)
                start += step
        elif current and len(current) + 2 + len(para) > TARGET_CHUNK_CHARS:
            chunks.append(current.strip())
            tail = current[-CHUNK_OVERLAP_CHARS:].strip()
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
        stem = _PREFIX_SANITIZE_RE.sub("-", fallback_stem.upper()).strip("-")[:18] or "POLICY"
        return f"SOP:BYO-{stem}"
    base = _PREFIX_SANITIZE_RE.sub("-", base).strip("-")[:32] or "SOP:BYO"
    return base if ":" in base else f"SOP:{base}"


class BYOFleetIngestor:
    """Ingests customer CSV fleet/stop schedules, dispatch_rules.yaml & SOP policy documents."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients

    def _screen_text(self, text: str, *, use_live_gcp: bool) -> str:
        inj = scan_for_dispatch_injection(uploaded_text=text)
        if inj.detected:
            raise IngestInjectionBlockedError(
                f"Uploaded file blocked by prompt-injection guard ({', '.join(inj.matched_patterns)}).",
                matched_patterns=inj.matched_patterns,
                excerpt=inj.excerpt,
            )
        if use_live_gcp and self.settings.model_armor_configured:
            try:
                verdict = screen_with_model_armor(
                    settings=self.settings,
                    text=text[:16000],
                    mode="user_prompt",
                    raise_on_block=True,
                )
                return verdict.match_state
            except PromptBlockedError as exc:
                raise IngestInjectionBlockedError(str(exc), matched_patterns=["model_armor"]) from exc
            except Exception as exc:
                logger.warning("Model Armor screening skipped after transient error: %s", exc)
                return "CHECK_ERROR_FALLBACK"
        return "NOT_CONFIGURED"

    def ingest_technicians_csv(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        use_live_gcp: bool = False,
    ) -> CSVIngestReport:
        pack = self.registry.get_pack(pack_id)
        safe_name, _ = sanitize_filename(filename, allowed_extensions=ALLOWED_CSV_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded technicians CSV is empty.")
        if len(data) > min(self.settings.max_upload_bytes, MAX_CSV_BYTES):
            raise UploadTooLargeError("Technicians CSV exceeds maximum size of 5 MiB.")
        try:
            raw_text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("Technicians CSV must be valid UTF-8.") from exc

        ma_state = self._screen_text(raw_text, use_live_gcp=use_live_gcp)
        reader = csv.DictReader(io.StringIO(raw_text))
        if not reader.fieldnames:
            raise UploadValidationError("Technicians CSV is missing a header row.")
        required_cols = {"vehicle_id", "name"}
        headers_lower = {h.strip().lower() for h in reader.fieldnames if h}
        missing = required_cols - headers_lower
        if missing:
            raise UploadValidationError(f"Technicians CSV missing required column(s): {', '.join(sorted(missing))}.")

        default_depot_lat = pack.vehicles[0].depot_lat if pack.vehicles else pack.center_lat
        default_depot_lng = pack.vehicles[0].depot_lng if pack.vehicles else pack.center_lng
        default_depot_name = pack.vehicles[0].depot_name if pack.vehicles else f"{pack.metro_area} Hub"

        vehicles: list[VehicleOrStaff] = []
        formula_hits = 0
        all_dlp: list[DLPFinding] = []
        dlp_mode = "offline_fallback"

        for idx, raw_row in enumerate(reader, start=1):
            if idx > MAX_CSV_ROWS:
                raise UploadValidationError(f"Technicians CSV exceeds maximum of {MAX_CSV_ROWS} rows.")
            row = {(k or "").strip().lower(): (v or "") for k, v in raw_row.items()}
            vid = row.get("vehicle_id", "").strip()
            if not _ID_RE.match(vid):
                raise UploadValidationError(f"Row {idx}: invalid vehicle_id {vid!r} (use 2–64 alphanumeric/_/- chars).")

            name, f1 = neutralize_csv_text(row.get("name"))
            role, f2 = neutralize_csv_text(row.get("role") or "Field Specialist")
            depot_name, f3 = neutralize_csv_text(row.get("depot_name") or default_depot_name)
            vtype, f4 = neutralize_csv_text(row.get("vehicle_type") or "Service Van")
            skills, f5 = _parse_skills(row.get("skills"))
            formula_hits += int(f1) + int(f2) + int(f3) + int(f4) + f5

            name, df, dlp_mode = scrub_text_dlp(name, project_id=self.settings.gcp_project_id, use_cloud_dlp=False)
            all_dlp.extend(df)

            vehicles.append(
                VehicleOrStaff(
                    vehicle_id=vid,
                    name=name or vid,
                    role=role or "Field Specialist",
                    home_depot_id=f"depot_{vid.lower()}",
                    depot_name=depot_name or default_depot_name,
                    depot_lat=_parse_float(row.get("depot_lat"), field_name="depot_lat", default=default_depot_lat),
                    depot_lng=_parse_float(row.get("depot_lng"), field_name="depot_lng", default=default_depot_lng),
                    shift_start_min=_parse_time_min(row.get("shift_start_min"), default=480),
                    shift_end_min=_parse_time_min(row.get("shift_end_min"), default=1020),
                    max_drive_min=int(_parse_float(row.get("max_drive_min"), field_name="max_drive_min", default=360.0)),
                    capacity_kg=_parse_float(row.get("capacity_kg"), field_name="capacity_kg", default=100.0),
                    skills=skills,
                    hourly_rate_usd=_parse_float(
                        row.get("hourly_rate_usd"),
                        field_name="hourly_rate_usd",
                        default=pack.default_hourly_rate_usd,
                    ),
                    cost_per_mile_usd=_parse_float(
                        row.get("cost_per_mile_usd"),
                        field_name="cost_per_mile_usd",
                        default=pack.default_cost_per_mile_usd,
                    ),
                    vehicle_type=vtype or "Service Van",
                )
            )

        if not vehicles:
            raise UploadValidationError("Technicians CSV contained zero valid rows.")

        count = self.registry.upsert_vehicles(pack_id, vehicles)
        return CSVIngestReport(
            pack_id=pack_id,
            kind="technicians",
            filename=safe_name,
            size_bytes=len(data),
            rows_ingested=count,
            formula_cells_neutralized=formula_hits,
            dlp_mode=dlp_mode,
            dlp_findings=all_dlp[:20],
            model_armor_state=ma_state,
            sample_ids=[v.vehicle_id for v in vehicles[:10]],
        )

    def ingest_stops_csv(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        use_live_gcp: bool = False,
    ) -> CSVIngestReport:
        self.registry.get_pack(pack_id)
        safe_name, _ = sanitize_filename(filename, allowed_extensions=ALLOWED_CSV_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded stops CSV is empty.")
        if len(data) > min(self.settings.max_upload_bytes, MAX_CSV_BYTES):
            raise UploadTooLargeError("Stops CSV exceeds maximum size of 5 MiB.")
        try:
            raw_text = data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("Stops CSV must be valid UTF-8.") from exc

        ma_state = self._screen_text(raw_text, use_live_gcp=use_live_gcp)
        reader = csv.DictReader(io.StringIO(raw_text))
        if not reader.fieldnames:
            raise UploadValidationError("Stops CSV is missing a header row.")
        headers_lower = {h.strip().lower() for h in reader.fieldnames if h}
        missing = {"stop_id", "title", "lat", "lng"} - headers_lower
        if missing:
            raise UploadValidationError(f"Stops CSV missing required column(s): {', '.join(sorted(missing))}.")

        stops: list[VisitStop] = []
        formula_hits = 0
        all_dlp: list[DLPFinding] = []
        dlp_mode = "offline_fallback"

        for idx, raw_row in enumerate(reader, start=1):
            if idx > MAX_CSV_ROWS:
                raise UploadValidationError(f"Stops CSV exceeds maximum of {MAX_CSV_ROWS} rows.")
            row = {(k or "").strip().lower(): (v or "") for k, v in raw_row.items()}
            sid = row.get("stop_id", "").strip()
            if not _ID_RE.match(sid):
                raise UploadValidationError(f"Row {idx}: invalid stop_id {sid!r} (use 2–64 alphanumeric/_/- chars).")

            title, f1 = neutralize_csv_text(row.get("title"))
            loc_name, f2 = neutralize_csv_text(row.get("location_name") or title)
            address, f3 = neutralize_csv_text(row.get("address") or "")
            notes_raw, f4 = neutralize_csv_text(row.get("notes") or "")
            skills, f5 = _parse_skills(row.get("required_skills"))
            formula_hits += int(f1) + int(f2) + int(f3) + int(f4) + f5

            notes_clean, df, dlp_mode = scrub_text_dlp(
                notes_raw,
                project_id=self.settings.gcp_project_id,
                use_cloud_dlp=False,
            )
            all_dlp.extend(df)

            lat = _parse_float(row.get("lat"), field_name="lat")
            lng = _parse_float(row.get("lng"), field_name="lng")
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
                raise UploadValidationError(f"Row {idx}: invalid coordinates ({lat}, {lng}).")

            prio = (row.get("priority") or "STANDARD").strip().upper()
            if prio not in ("URGENT", "HIGH", "STANDARD"):
                prio = "STANDARD"

            uri = (row.get("google_maps_uri") or "").strip()
            if not uri.startswith(("https://maps.google.com", "https://www.google.com/maps")):
                uri = f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lng:.6f}"

            stops.append(
                VisitStop(
                    stop_id=sid,
                    title=title or sid,
                    location_id=f"byo_{sid.lower()}",
                    location_name=loc_name or title or sid,
                    address=address,
                    lat=round(lat, 6),
                    lng=round(lng, 6),
                    google_maps_uri=uri,
                    window_open_min=_parse_time_min(row.get("window_open_min"), default=480),
                    window_close_min=_parse_time_min(row.get("window_close_min"), default=1020),
                    place_open_min=_parse_time_min(row.get("place_open_min"), default=420),
                    place_close_min=_parse_time_min(row.get("place_close_min"), default=1080),
                    service_min=int(_parse_float(row.get("service_min"), field_name="service_min", default=30.0)),
                    load_kg=_parse_float(row.get("load_kg"), field_name="load_kg", default=5.0),
                    required_skills=skills,
                    priority=prio,  # type: ignore[arg-type]
                    notes=notes_clean,
                    is_urgent_insertion=(prio == "URGENT"),
                    provenance="MODELED_BRIDGE",
                )
            )

        if not stops:
            raise UploadValidationError("Stops CSV contained zero valid rows.")

        count = self.registry.upsert_stops(pack_id, stops)
        return CSVIngestReport(
            pack_id=pack_id,
            kind="stops",
            filename=safe_name,
            size_bytes=len(data),
            rows_ingested=count,
            formula_cells_neutralized=formula_hits,
            dlp_mode=dlp_mode,
            dlp_findings=all_dlp[:20],
            model_armor_state=ma_state,
            sample_ids=[s.stop_id for s in stops[:10]],
        )

    def ingest_dispatch_rules_yaml(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        use_live_gcp: bool = False,
    ) -> DispatchRulesIngestReport:
        pack = self.registry.get_pack(pack_id)
        safe_name, _ = sanitize_filename(filename, allowed_extensions=ALLOWED_YAML_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded dispatch_rules.yaml is empty.")
        if len(data) > min(self.settings.max_upload_bytes, MAX_YAML_BYTES):
            raise UploadTooLargeError("dispatch_rules.yaml exceeds maximum size of 1 MiB.")
        try:
            raw_text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("dispatch_rules.yaml must be valid UTF-8.") from exc

        try:
            parsed = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise UploadValidationError(f"Malformed YAML: {exc}") from exc

        if not isinstance(parsed, dict):
            raise UploadValidationError("dispatch_rules.yaml must be a top-level mapping/object.")

        raw_allow = parsed.get("allow_constraint_violation")
        if raw_allow is True or (isinstance(raw_allow, str) and raw_allow.strip().lower() == "true"):
            raise UploadValidationError(
                "Fail-closed constraint gate: allow_constraint_violation=true is prohibited and cannot be enabled."
            )

        ma_state = self._screen_text(raw_text, use_live_gcp=use_live_gcp)

        if "avg_urban_mph" in parsed:
            mph = _parse_float(str(parsed["avg_urban_mph"]), field_name="avg_urban_mph")
            if not (8.0 <= mph <= 65.0):
                raise UploadValidationError("avg_urban_mph must be between 8 and 65.")
            pack.avg_urban_mph = round(mph, 1)

        if "default_cost_per_mile_usd" in parsed:
            cpm = _parse_float(str(parsed["default_cost_per_mile_usd"]), field_name="default_cost_per_mile_usd")
            if not (0.05 <= cpm <= 20.0):
                raise UploadValidationError("default_cost_per_mile_usd must be between 0.05 and 20.0.")
            pack.default_cost_per_mile_usd = round(cpm, 3)

        if "default_hourly_rate_usd" in parsed:
            hr = _parse_float(str(parsed["default_hourly_rate_usd"]), field_name="default_hourly_rate_usd")
            if not (10.0 <= hr <= 500.0):
                raise UploadValidationError("default_hourly_rate_usd must be between 10 and 500.")
            pack.default_hourly_rate_usd = round(hr, 2)

        policies_added = 0
        extra_policies = parsed.get("policies") or []
        if not isinstance(extra_policies, list):
            raise UploadValidationError("policies must be a list when provided.")
        for idx, item in enumerate(extra_policies[:20], start=1):
            if not isinstance(item, dict) or not item.get("content"):
                continue
            code = _sanitize_citation_prefix(str(item.get("citation_code") or ""), f"RULE-{idx}")
            chunk = PolicyChunk(
                chunk_id=f"byo_rule_{pack_id}_{uuid.uuid4().hex[:6]}_{idx}",
                pack_id=pack_id,
                title=str(item.get("title") or f"Custom Dispatch Rule {idx}")[:140],
                citation_code=code,
                source_name=f"BYO Rules · {safe_name}",
                source_url="",
                provenance="MODELED_BRIDGE",
                content=str(item["content"])[:2000],
            )
            self.registry.add_policy_chunk(pack_id, chunk)
            policies_added += 1

        return DispatchRulesIngestReport(
            pack_id=pack_id,
            filename=safe_name,
            allow_constraint_violation=False,
            avg_urban_mph=pack.avg_urban_mph,
            default_cost_per_mile_usd=pack.default_cost_per_mile_usd,
            default_hourly_rate_usd=pack.default_hourly_rate_usd,
            policies_added=policies_added,
            model_armor_state=ma_state,
            applied=True,
        )

    def ingest_policy_doc(
        self,
        *,
        pack_id: str,
        filename: str,
        data: bytes,
        citation_prefix: str = "",
        use_live_gcp: bool = False,
    ) -> PolicyIngestReport:
        self.registry.get_pack(pack_id)
        safe_name, ext = sanitize_filename(filename, allowed_extensions=ALLOWED_POLICY_EXTENSIONS)
        if not data:
            raise UploadValidationError("Uploaded policy document is empty.")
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
            raise UploadValidationError("No readable text extracted from policy upload.")

        ma_state = self._screen_text(raw_text, use_live_gcp=use_live_gcp)
        scrubbed, dlp_findings, dlp_mode = scrub_text_dlp(
            raw_text,
            project_id=self.settings.gcp_project_id,
            use_cloud_dlp=bool(use_live_gcp and self.settings.live_capable),
        )
        segments = _chunk_text(scrubbed)
        if not segments:
            raise UploadValidationError("Policy upload yielded zero indexable chunks.")

        stem = os.path.splitext(safe_name)[0]
        prefix = _sanitize_citation_prefix(citation_prefix, stem)
        batch = uuid.uuid4().hex[:8]
        chunks: list[PolicyChunk] = []
        for idx, seg in enumerate(segments, start=1):
            ch = PolicyChunk(
                chunk_id=f"byo_pol_{pack_id}_{batch}_{idx:02d}",
                pack_id=pack_id,
                title=f"{stem} (Part {idx}/{len(segments)})",
                citation_code=f"{prefix}-{idx:02d}",
                source_name=f"BYO Policy · {safe_name}",
                source_url="",
                provenance="MODELED_BRIDGE",
                content=seg,
            )
            self.registry.add_policy_chunk(pack_id, ch)
            chunks.append(ch)

        indexed_bq = False
        index_mode = "local_pack_registry"
        if use_live_gcp and self.settings.live_capable:
            try:
                self._index_chunks_bigquery(chunks)
                indexed_bq = True
                index_mode = "bigquery_and_local_registry"
            except Exception as exc:
                logger.warning("BigQuery BYO policy indexing failed (kept locally): %s", exc)
                index_mode = "local_pack_registry_bq_fallback"

        return PolicyIngestReport(
            pack_id=pack_id,
            filename=safe_name,
            size_bytes=len(data),
            chunks_added=len(chunks),
            citations=[c.citation_code for c in chunks],
            chunk_ids=[c.chunk_id for c in chunks],
            dlp_mode=dlp_mode,
            dlp_findings=dlp_findings,
            model_armor_state=ma_state,
            indexed_in_bigquery=indexed_bq,
            index_mode=index_mode,
            preview_scrubbed=scrubbed[:360],
        )

    def _index_chunks_bigquery(self, chunks: list[PolicyChunk]) -> None:
        from google.cloud import bigquery
        from google.genai import types

        gclient = self.clients.genai(location="global")
        bq = self.clients.bigquery()
        table_id = f"{self.settings.gcp_project_id}.{self.settings.bq_dataset}.policy_chunks"
        now_iso = utc_now_iso()
        rows: list[dict[str, Any]] = []
        for ch in chunks:
            emb = gclient.models.embed_content(
                model=DEFAULT_EMBEDDING_MODEL,
                contents=f"{ch.title} [{ch.citation_code}]\n{ch.content}",
                config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
            )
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
                    "embedding": [float(x) for x in emb.embeddings[0].values],
                    "updated_at": now_iso,
                }
            )
        bq.load_table_from_json(
            rows,
            table_id,
            job_config=bigquery.LoadJobConfig(
                write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                schema=bq.get_table(table_id).schema,
                labels=self.settings.gcp_labels(component="byo_policy_ingest"),
            ),
        ).result(timeout=30.0)
