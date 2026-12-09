"""Self-service BYO Knowledge Base & SOP Document Ingestor with Cloud DLP PII Preview."""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import DEFAULT_EMBEDDING_MODEL, Settings
from app.core.dlp_guard import scrub_text_with_dlp
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import DLPRedactionSummary, KBChunk

ALLOWED_EXTENSIONS = frozenset({".txt", ".md", ".csv", ".json"})
MAX_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MiB
_TOKEN_RE = re.compile(r"[a-z0-9_.-]{3,}")


class UploadValidationError(ValueError):
    """Raised when an uploaded BYO document fails filename, extension, or content checks."""


class UploadTooLargeError(ValueError):
    """Raised when an uploaded BYO document exceeds MAX_UPLOAD_BYTES."""


def validate_upload_filename(raw_filename: str) -> str:
    """Reject traversal characters and non-allowlisted file extensions."""
    cleaned = (raw_filename or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise UploadValidationError("Invalid filename; path separators and traversal segments are prohibited.")
    safe = Path(cleaned).name
    if safe != cleaned:
        raise UploadValidationError("Invalid filename.")
    ext = Path(safe).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadValidationError(
            f"Unsupported file extension {ext!r}; allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )
    return safe


def _extract_sections(filename: str, text: str) -> list[tuple[str, str]]:
    ext = Path(filename).suffix.lower()
    if ext == ".json":
        try:
            data = json.loads(text)
            if isinstance(data, list):
                out: list[tuple[str, str]] = []
                for idx, item in enumerate(data[:20], start=1):
                    if isinstance(item, dict):
                        sec = str(item.get("section") or item.get("title") or f"Entry {idx}")[:80]
                        body = str(item.get("content") or json.dumps(item, ensure_ascii=False))
                        out.append((sec, body[:2000]))
                    else:
                        out.append((f"Entry {idx}", str(item)[:2000]))
                return out or [("JSON Document", text[:2000])]
        except json.JSONDecodeError:
            pass
    if ext == ".csv":
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)[:25]
        if rows:
            chunks: list[tuple[str, str]] = []
            for idx in range(0, len(rows), 5):
                batch = rows[idx : idx + 5]
                body = "\n".join(
                    "; ".join(f"{k}: {v}" for k, v in row.items() if v)
                    for row in batch
                )
                chunks.append((f"Rows {idx + 1}-{idx + len(batch)}", body[:2000]))
            return chunks

    # Markdown / plain text split on headings or double newlines
    parts = [p.strip() for p in re.split(r"\n(?=#{1,3}\s)|\n{2,}", text) if p.strip()]
    merged: list[tuple[str, str]] = []
    buf = ""
    sec_title = "Section 1"
    sec_idx = 1
    for p in parts:
        if p.startswith("#"):
            if buf:
                merged.append((sec_title, buf[:2000]))
                buf = ""
                sec_idx += 1
            first_line = p.splitlines()[0].lstrip("#").strip()
            sec_title = first_line[:80] or f"Section {sec_idx}"
            rest = "\n".join(p.splitlines()[1:]).strip()
            buf = rest
        else:
            if len(buf) + len(p) > 1200 and buf:
                merged.append((sec_title, buf[:2000]))
                sec_idx += 1
                sec_title = f"Section {sec_idx}"
                buf = p
            else:
                buf = f"{buf}\n\n{p}".strip() if buf else p
    if buf:
        merged.append((sec_title, buf[:2000]))
    return merged[:20] or [("Section 1", text[:2000])]


def _extract_keywords(text: str) -> list[str]:
    counts: dict[str, int] = {}
    stop = {"the", "and", "for", "with", "that", "this", "from", "are", "must", "shall", "will"}
    for tok in _TOKEN_RE.findall(text.lower()):
        if tok not in stop and not tok.isdigit():
            counts[tok] = counts.get(tok, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [w for w, _ in ranked[:8]]


class BYOKBIngestor:
    """Parses, DLP-scrubs, chunks, and indexes customer BYO SOP/KB uploads."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients
        self._chunks_by_id: dict[str, KBChunk] = {}

    def list_chunks(self, *, pack_id: str | None = None) -> list[KBChunk]:
        items = list(self._chunks_by_id.values())
        if pack_id:
            items = [c for c in items if c.pack_id == pack_id]
        return items

    def delete_chunk(self, chunk_id: str) -> bool:
        return self._chunks_by_id.pop(chunk_id, None) is not None

    def _index_live_bq_sync(self, chunks: list[KBChunk]) -> bool:
        if not self._settings.live_capable or not chunks:
            return False
        try:
            from google.cloud import bigquery

            genai_client = self._clients.genai(location="global")
            bq = self._clients.bigquery()
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            rows: list[dict[str, Any]] = []
            for ch in chunks:
                resp = genai_client.models.embed_content(
                    model=DEFAULT_EMBEDDING_MODEL,
                    contents=f"{ch.doc_title} | {ch.section}\n{ch.content}"[:5000],
                )
                vec = [float(v) for v in resp.embeddings[0].values]
                rows.append(
                    {
                        "chunk_id": ch.chunk_id,
                        "pack_id": ch.pack_id,
                        "doc_title": ch.doc_title,
                        "section": ch.section,
                        "source_name": ch.source_name,
                        "source_url": ch.source_url,
                        "license": ch.license,
                        "topic": ch.topic,
                        "content": ch.content,
                        "keywords": list(ch.keywords),
                        "data_origin": ch.data_origin,
                        "embedding": vec,
                        "updated_at": now_iso,
                    }
                )
            load_cfg = bigquery.LoadJobConfig(
                write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                labels=self._settings.gcp_labels(component="byo_kb_ingest"),
            )
            table_fqn = f"{self._settings.gcp_project_id}.{self._settings.bq_dataset}.kb_chunks"
            bq.load_table_from_json(rows, table_fqn, job_config=load_cfg).result()
            return True
        except Exception:
            return False

    async def ingest_bytes(
        self,
        *,
        pack_id: str,
        filename: str,
        raw_bytes: bytes,
        topic: str = "byo_custom_sop",
        live: bool = False,
    ) -> dict[str, Any]:
        safe_name = validate_upload_filename(filename)
        if len(raw_bytes) > MAX_UPLOAD_BYTES:
            raise UploadTooLargeError(
                f"Upload exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB maximum size."
            )
        if not raw_bytes.strip():
            raise UploadValidationError("Uploaded document is empty.")

        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("Uploaded KB document must be valid UTF-8 text.") from exc

        dlp: DLPRedactionSummary = await run_blocking(
            scrub_text_with_dlp,
            decoded,
            project_id=self._settings.gcp_project_id,
            use_cloud_dlp=(live and self._settings.live_capable),
        )
        sections = _extract_sections(safe_name, dlp.scrubbed_text)
        stem = re.sub(r"[^A-Za-z0-9]+", "-", Path(safe_name).stem).strip("-").upper()[:16] or "DOC"
        batch_id = uuid.uuid4().hex[:4].upper()

        created: list[KBChunk] = []
        for idx, (sec_title, body) in enumerate(sections, start=1):
            cid = f"BYO-{stem}-{batch_id}-{idx:02d}"
            chunk = KBChunk(
                chunk_id=cid,
                pack_id=pack_id,
                doc_title=safe_name,
                section=sec_title,
                source_name=f"BYO Upload ({safe_name})",
                source_url="",
                license="Customer Proprietary",
                topic=topic.strip() or "byo_custom_sop",
                content=body,
                keywords=_extract_keywords(f"{sec_title} {body}"),
                data_origin="BYO_UPLOAD",
            )
            self._chunks_by_id[cid] = chunk
            created.append(chunk)

        indexed_bq = False
        if live and self._settings.live_capable:
            indexed_bq = await run_blocking(self._index_live_bq_sync, created)

        return {
            "pack_id": pack_id,
            "filename": safe_name,
            "chunks_created": len(created),
            "indexed_in_bigquery": indexed_bq,
            "dlp_summary": dlp.model_dump(),
            "preview_scrubbed_excerpt": dlp.scrubbed_text[:600],
            "chunks": [c.model_dump() for c in created],
        }
