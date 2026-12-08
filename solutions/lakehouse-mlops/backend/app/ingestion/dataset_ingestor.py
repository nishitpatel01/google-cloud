"""BYO Dataset, Apache Parquet/CSV upload validator, DLP scrubber, and metrics.yaml validator."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Any

import pyarrow.parquet as pq
import yaml

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.ingestion.dlp_guard import inspect_and_redact_text

ALLOWED_DATA_EXTENSIONS = frozenset({".csv", ".parquet"})
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap
_SAFE_TABLE_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,60}$")


class UploadValidationError(ValueError):
    """Raised on disallowed file type, oversized payload, path traversal, or malformed data."""


def validate_upload_filename(filename: str) -> str:
    raw = (filename or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw:
        raise UploadValidationError("Invalid filename (path traversal characters forbidden)")
    ext = Path(raw).suffix.lower()
    if ext not in ALLOWED_DATA_EXTENSIONS:
        raise UploadValidationError(
            f"Unsupported file extension {ext!r}; allowed: {sorted(ALLOWED_DATA_EXTENSIONS)}"
        )
    return raw


def sanitize_table_name(raw_name: str) -> str:
    stem = Path(raw_name).stem.lower()
    cleaned = re.sub(r"[^a-z0-9_]+", "_", stem).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"byo_{cleaned}" if cleaned else "byo_table"
    return f"byo_{cleaned}"[:60] if not cleaned.startswith("byo_") else cleaned[:60]


def parse_and_scan_upload(
    *,
    filename: str,
    content: bytes,
    settings: Settings,
    clients: GCPClientPool,
    load_to_bigquery: bool = False,
    target_table_name: str | None = None,
    use_cloud_dlp: bool = False,
) -> dict[str, Any]:
    """Validate CSV or Apache Parquet upload, run DLP PII redaction, and optionally load to BigQuery."""
    safe_name = validate_upload_filename(filename)
    if not content:
        raise UploadValidationError("Uploaded file is empty")
    if len(content) > MAX_UPLOAD_BYTES:
        raise UploadValidationError(
            f"Uploaded file ({len(content) // 1024} KiB) exceeds 10 MiB safety limit"
        )

    ext = Path(safe_name).suffix.lower()
    columns: list[dict[str, str]] = []
    preview_rows: list[dict[str, Any]] = []
    total_rows = 0

    if ext == ".parquet":
        try:
            tbl = pq.read_table(io.BytesIO(content))
        except Exception as exc:
            raise UploadValidationError(f"Invalid Apache Parquet file: {exc}") from exc
        total_rows = tbl.num_rows
        columns = [{"name": f.name, "type": str(f.type)} for f in tbl.schema]
        raw_rows = tbl.slice(0, 25).to_pylist()
    else:
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("CSV file must be valid UTF-8 text") from exc
        reader = csv.DictReader(io.StringIO(decoded))
        if not reader.fieldnames:
            raise UploadValidationError("CSV file has no header row")
        columns = [{"name": str(c), "type": "STRING"} for c in reader.fieldnames if c]
        raw_rows = []
        for idx, row in enumerate(reader):
            total_rows += 1
            if idx < 25:
                raw_rows.append(dict(row))

    # Run DLP PII scan on serialized preview sample
    sample_blob = "\n".join(str(r) for r in raw_rows[:25])
    dlp_res = inspect_and_redact_text(
        sample_blob,
        settings=settings,
        clients=clients,
        use_cloud_dlp=use_cloud_dlp,
    )

    # Redact string cells in preview rows so PII never echoes back to UI
    for row in raw_rows[:10]:
        clean_row: dict[str, Any] = {}
        for k, v in row.items():
            if isinstance(v, str):
                clean_row[str(k)] = inspect_and_redact_text(
                    v, settings=settings, clients=clients, use_cloud_dlp=False
                ).redacted_text
            else:
                clean_row[str(k)] = v
        preview_rows.append(clean_row)

    table_name = sanitize_table_name(target_table_name or safe_name)
    if not _SAFE_TABLE_RE.match(table_name):
        raise UploadValidationError(f"Invalid target BigQuery table name: {table_name!r}")

    loaded_table = ""
    if load_to_bigquery and settings.live_capable:
        from google.cloud import bigquery

        bq = clients.bigquery()
        fq_table = f"{clients.project_id}.{settings.bq_dataset}.{table_name}"
        labels = settings.gcp_labels(component="byo_dataset_ingest")
        if ext == ".parquet":
            cfg = bigquery.LoadJobConfig(
                source_format=bigquery.SourceFormat.PARQUET,
                write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
                labels=labels,
            )
            bq.load_table_from_file(io.BytesIO(content), fq_table, job_config=cfg).result()
        else:
            cfg = bigquery.LoadJobConfig(
                source_format=bigquery.SourceFormat.CSV,
                skip_leading_rows=1,
                autodetect=True,
                write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
                labels=labels,
            )
            redacted_csv = dlp_res.redacted_text if dlp_res.total_findings > 0 else content.decode("utf-8-sig")
            bq.load_table_from_file(
                io.BytesIO(redacted_csv.encode("utf-8")), fq_table, job_config=cfg
            ).result()
        loaded_table = f"{settings.bq_dataset}.{table_name}"

    return {
        "filename": safe_name,
        "format": ext.lstrip("."),
        "size_bytes": len(content),
        "total_rows": total_rows,
        "columns": columns,
        "preview_rows": preview_rows,
        "dlp_engine": dlp_res.engine,
        "pii_findings_total": dlp_res.total_findings,
        "pii_findings_by_type": dlp_res.findings_by_type,
        "target_table": f"{settings.bq_dataset}.{table_name}",
        "loaded_to_bigquery": bool(loaded_table),
    }


def validate_metrics_yaml(raw_yaml: str) -> dict[str, Any]:
    """Parse and validate a customer semantic metrics.yaml glossary."""
    if not (raw_yaml or "").strip():
        raise UploadValidationError("metrics.yaml content cannot be empty")
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        raise UploadValidationError(f"Invalid YAML syntax: {exc}") from exc
    if not isinstance(parsed, dict):
        raise UploadValidationError("metrics.yaml root must be a YAML mapping")
    glossary = parsed.get("glossary")
    if not isinstance(glossary, dict) or not glossary:
        raise UploadValidationError("metrics.yaml must include a non-empty 'glossary' mapping")
    metrics_list: list[dict[str, str]] = []
    for metric_name, spec in glossary.items():
        if not isinstance(spec, dict) or not spec.get("formula"):
            raise UploadValidationError(f"Metric {metric_name!r} must define a 'formula'")
        metrics_list.append(
            {
                "metric": str(metric_name),
                "formula": str(spec["formula"]),
                "unit": str(spec.get("unit", "")),
                "notes": str(spec.get("notes", "")),
            }
        )
    return {
        "valid": True,
        "metric_count": len(metrics_list),
        "metrics": metrics_list,
        "join_rules": list(parsed.get("join_rules", [])),
    }
