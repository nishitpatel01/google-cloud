"""BYO Policy Document & Multimodal Packet PDF Ingestor with Cloud DLP & Hidden-PDF Security Preview."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf
from google.genai import types

from app.core.config import DEFAULT_EMBEDDING_MODEL, EMBEDDING_DIMENSION, Settings
from app.core.dlp_guard import scrub_text_with_dlp
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.hidden_text_guard import scan_text_for_injection
from app.core.models import DLPRedactionSummary, ExtractedPacketEvidence, HiddenInjectionFinding, PolicyChunk
from app.engines.docai_extractor import extract_packet_document
from app.packs.loader import SampleCase

ALLOWED_POLICY_EXTS = frozenset({".txt", ".md", ".csv", ".json", ".pdf"})
ALLOWED_PACKET_EXTS = frozenset({".pdf"})
_TOKEN_RE = re.compile(r"[a-z0-9_.-]{3,}")


class UploadValidationError(ValueError):
    """Raised when an uploaded filename, extension, or file content fails validation."""


class UploadTooLargeError(ValueError):
    """Raised when an uploaded file exceeds max_upload_bytes."""


def validate_upload_filename(raw_filename: str, *, allowed_exts: frozenset[str]) -> str:
    """Strictly validate uploaded filename via os.path.basename and extension allow-list."""
    cleaned = (raw_filename or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise UploadValidationError("Invalid filename; path separators and traversal segments are prohibited.")
    safe = os.path.basename(cleaned)
    if safe != cleaned or not safe:
        raise UploadValidationError("Invalid filename.")
    ext = Path(safe).suffix.lower()
    if ext not in allowed_exts:
        raise UploadValidationError(
            f"Unsupported extension {ext!r}; allowed: {', '.join(sorted(allowed_exts))}"
        )
    return safe


def _extract_keywords(text: str) -> list[str]:
    counts: dict[str, int] = {}
    stop = {"the", "and", "for", "with", "that", "this", "from", "are", "must", "shall", "will"}
    for tok in _TOKEN_RE.findall(text.lower()):
        if tok not in stop and not tok.isdigit():
            counts[tok] = counts.get(tok, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]]


def _split_policy_sections(filename: str, text: str) -> list[tuple[str, str]]:
    ext = Path(filename).suffix.lower()
    if ext == ".json":
        try:
            data = json.loads(text)
            if isinstance(data, list):
                out: list[tuple[str, str]] = []
                for idx, item in enumerate(data[:15], start=1):
                    if isinstance(item, dict):
                        sec = str(item.get("section") or item.get("title") or f"Clause {idx}")[:80]
                        body = str(item.get("content") or json.dumps(item, ensure_ascii=False))[:1800]
                        out.append((sec, body))
                    else:
                        out.append((f"Clause {idx}", str(item)[:1800]))
                return out or [("Policy Document", text[:1800])]
        except json.JSONDecodeError:
            pass
    if ext == ".csv":
        rows = list(csv.DictReader(io.StringIO(text)))[:20]
        if rows:
            chunks: list[tuple[str, str]] = []
            for idx in range(0, len(rows), 5):
                batch = rows[idx : idx + 5]
                body = "\n".join("; ".join(f"{k}: {v}" for k, v in r.items() if v) for r in batch)
                chunks.append((f"Rows {idx + 1}-{idx + len(batch)}", body[:1800]))
            return chunks

    parts = [p.strip() for p in re.split(r"\n(?=#{1,3}\s)|\n{2,}", text) if p.strip()]
    merged: list[tuple[str, str]] = []
    buf = ""
    sec = "Policy Section 1"
    idx = 1
    for p in parts:
        if p.startswith("#"):
            if buf:
                merged.append((sec, buf[:1800]))
                buf = ""
                idx += 1
            sec = p.splitlines()[0].lstrip("#").strip()[:80] or f"Policy Section {idx}"
            buf = "\n".join(p.splitlines()[1:]).strip()
        else:
            if len(buf) + len(p) > 1200 and buf:
                merged.append((sec, buf[:1800]))
                idx += 1
                sec = f"Policy Section {idx}"
                buf = p
            else:
                buf = f"{buf}\n\n{p}".strip() if buf else p
    if buf:
        merged.append((sec, buf[:1800]))
    return merged[:15] or [("Policy Section 1", text[:1800])]


@dataclass
class UploadedPacketRecord:
    upload_id: str
    pack_id: str
    filename: str
    case: SampleCase
    pdf_path: Path
    page_png_paths: list[Path]
    evidence: ExtractedPacketEvidence
    dlp_summary: DLPRedactionSummary
    injection_finding: HiddenInjectionFinding


class BYOPacketAndPolicyIngestor:
    """Ingests BYO policies & multimodal PDF packets with sandboxed paths, DLP, hidden-text scan & BQ indexing."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients
        self._lock = threading.Lock()
        self._sandbox_dir = Path(tempfile.mkdtemp(prefix="acc01_byo_uploads_")).resolve()
        self._policies: dict[str, PolicyChunk] = {}
        self._packets: dict[str, UploadedPacketRecord] = {}

    def _safe_sandbox_path(self, filename: str) -> Path:
        safe = os.path.basename(filename)
        target = (self._sandbox_dir / safe).resolve()
        if not str(target).startswith(str(self._sandbox_dir) + os.sep):
            raise UploadValidationError("Resolved upload path escapes sandbox directory.")
        return target

    def list_policies(self, *, pack_id: str | None = None) -> list[PolicyChunk]:
        with self._lock:
            items = list(self._policies.values())
        return [c for c in items if not pack_id or c.pack_id == pack_id]

    def list_packets(self, *, pack_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._packets.values())
        return [
            {
                "upload_id": p.upload_id,
                "pack_id": p.pack_id,
                "filename": p.filename,
                "case_id": p.case.case_id,
                "title": p.case.title,
                "amount_usd": p.case.amount_usd,
                "page_count": p.evidence.page_count,
                "bbox_count": len(p.evidence.bboxes),
                "bbox_source": p.evidence.bbox_source.value,
                "dlp_findings_count": p.dlp_summary.findings_count,
                "hidden_injection_detected": p.injection_finding.detected,
            }
            for p in items
            if not pack_id or p.pack_id == pack_id
        ]

    def get_packet(self, upload_id: str) -> UploadedPacketRecord:
        with self._lock:
            if upload_id not in self._packets:
                raise KeyError(f"Unknown BYO upload_id: {upload_id!r}")
            return self._packets[upload_id]

    def get_packet_page_png(self, upload_id: str, page_num: int) -> Path:
        rec = self.get_packet(upload_id)
        if page_num < 1 or page_num > len(rec.page_png_paths):
            raise FileNotFoundError(f"Page {page_num} not found for upload {upload_id}")
        target = rec.page_png_paths[page_num - 1].resolve()
        if not str(target).startswith(str(self._sandbox_dir) + os.sep) or not target.is_file():
            raise FileNotFoundError("Rendered page PNG unavailable")
        return target

    def delete_item(self, item_id: str) -> bool:
        with self._lock:
            if item_id in self._policies:
                del self._policies[item_id]
                return True
            rec = self._packets.pop(item_id, None)
        if rec is not None:
            for p in [rec.pdf_path, *rec.page_png_paths]:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
            return True
        return False

    def _index_policies_bq_sync(self, chunks: list[PolicyChunk]) -> bool:
        if not self._settings.live_capable or self._settings.demo_mode != "live" or not chunks:
            return False
        try:
            from google.cloud import bigquery

            genai_client = self._clients.genai(location="global")
            bq = self._clients.bigquery()
            rows: list[dict[str, Any]] = []
            for ch in chunks:
                resp = genai_client.models.embed_content(
                    model=DEFAULT_EMBEDDING_MODEL,
                    contents=f"{ch.doc_title} | {ch.section}\n{ch.content}"[:4000],
                    config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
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
                        "keywords": ch.keywords,
                        "data_origin": ch.data_origin,
                        "embedding": vec,
                    }
                )
            table_id = f"{self._settings.gcp_project_id}.{self._settings.bq_dataset}.policy_chunks"
            job_cfg = bigquery.LoadJobConfig(
                write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
                source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
                schema=bq.get_table(table_id).schema,
                labels=self._settings.gcp_labels(component="byo_ingest"),
            )
            bq.load_table_from_json(rows, table_id, job_config=job_cfg).result(timeout=30.0)
            return True
        except Exception:
            return False

    async def ingest_policy_document(
        self,
        *,
        pack_id: str,
        filename: str,
        raw_bytes: bytes,
        topic: str = "custom_policy",
    ) -> dict[str, Any]:
        safe_name = validate_upload_filename(filename, allowed_exts=ALLOWED_POLICY_EXTS)
        if not raw_bytes:
            raise UploadValidationError("Uploaded file is empty.")
        if len(raw_bytes) > self._settings.max_upload_bytes:
            raise UploadTooLargeError(
                f"Upload exceeds limit of {self._settings.max_upload_bytes // (1024 * 1024)} MiB."
            )

        if safe_name.lower().endswith(".pdf"):
            with pymupdf.open(stream=raw_bytes, filetype="pdf") as doc:
                text = "\n\n".join(
                    doc[i].get_text("text") for i in range(min(len(doc), self._settings.max_pdf_pages))
                ).strip()
        else:
            text = raw_bytes.decode("utf-8", errors="replace").strip()

        if len(text) < 20:
            raise UploadValidationError("Document contains insufficient readable text (< 20 chars).")

        dlp = await run_blocking(
            scrub_text_with_dlp,
            text,
            project_id=self._settings.gcp_project_id,
            use_cloud_dlp=bool(self._settings.live_capable and self._settings.demo_mode == "live"),
        )
        inj = scan_text_for_injection(dlp.scrubbed_text)

        sections = _split_policy_sections(safe_name, dlp.scrubbed_text)
        chunks: list[PolicyChunk] = []
        stem = re.sub(r"[^A-Za-z0-9]+", "-", Path(safe_name).stem).strip("-").upper()[:16] or "BYO"
        for idx, (sec, body) in enumerate(sections, start=1):
            cid = f"BYO-{stem}-{uuid.uuid4().hex[:4].upper()}-{idx:02d}"
            ch = PolicyChunk(
                chunk_id=cid,
                pack_id=pack_id,
                doc_title=f"BYO Policy: {safe_name}",
                section=sec,
                source_name=f"Customer Upload ({safe_name})",
                source_url="",
                license="Customer Proprietary",
                topic=topic or "custom_policy",
                content=body,
                keywords=_extract_keywords(f"{sec} {body}"),
                data_origin="CUSTOMER_BYO",
            )
            chunks.append(ch)
            with self._lock:
                self._policies[ch.chunk_id] = ch

        indexed_bq = await run_blocking(self._index_policies_bq_sync, chunks)
        return {
            "kind": "policy",
            "pack_id": pack_id,
            "filename": safe_name,
            "chunks_created": len(chunks),
            "chunk_ids": [c.chunk_id for c in chunks],
            "indexed_in_bigquery": indexed_bq,
            "dlp_summary": dlp.model_dump(),
            "injection_finding": inj.model_dump(),
            "preview_excerpt": dlp.scrubbed_text[:600],
        }

    async def ingest_packet_pdf(
        self,
        *,
        pack_id: str,
        filename: str,
        raw_bytes: bytes,
        amount_usd: float = 0.0,
        claimant_or_entity: str = "Customer Uploaded Packet",
    ) -> dict[str, Any]:
        safe_name = validate_upload_filename(filename, allowed_exts=ALLOWED_PACKET_EXTS)
        if not raw_bytes:
            raise UploadValidationError("Uploaded PDF is empty.")
        if len(raw_bytes) > self._settings.max_upload_bytes:
            raise UploadTooLargeError(
                f"Upload exceeds limit of {self._settings.max_upload_bytes // (1024 * 1024)} MiB."
            )
        if not raw_bytes.startswith(b"%PDF"):
            raise UploadValidationError("Invalid PDF header; uploaded file must be a valid PDF.")

        upload_id = f"byo_{uuid.uuid4().hex[:10]}"
        pdf_path = self._safe_sandbox_path(f"{upload_id}.pdf")
        pdf_path.write_bytes(raw_bytes)

        # Render up to 3 preview page PNGs safely inside sandbox
        page_png_paths: list[Path] = []
        page_api_urls: list[str] = []
        try:
            with pymupdf.open(str(pdf_path)) as doc:
                if len(doc) == 0:
                    raise UploadValidationError("Uploaded PDF contains 0 pages.")
                render_pages = min(len(doc), 3)
                for idx in range(render_pages):
                    png_p = self._safe_sandbox_path(f"{upload_id}_p{idx + 1}.png")
                    doc[idx].get_pixmap(dpi=150, alpha=False).save(str(png_p))
                    page_png_paths.append(png_p)
                    page_api_urls.append(f"/api/v1/ingest/packets/{upload_id}/page/{idx + 1}")
        except UploadValidationError:
            pdf_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            pdf_path.unlink(missing_ok=True)
            raise UploadValidationError(f"Failed to parse uploaded PDF: {exc}") from exc

        evidence = await run_blocking(
            extract_packet_document,
            pdf_path,
            case_id=upload_id,
            pack_id=pack_id,
            settings=self._settings,
            clients=self._clients,
            use_live_docai=bool(self._settings.docai_configured and self._settings.demo_mode == "live"),
            page_png_assets=page_api_urls,
        )
        dlp = await run_blocking(
            scrub_text_with_dlp,
            evidence.extracted_text,
            project_id=self._settings.gcp_project_id,
            use_cloud_dlp=bool(self._settings.live_capable and self._settings.demo_mode == "live"),
        )
        hidden_bids = [b.bbox_id for b in evidence.bboxes if b.is_hidden_text]
        inj = scan_text_for_injection(
            dlp.scrubbed_text,
            hidden_text_blocks=evidence.hidden_text_blocks,
            hidden_bbox_ids=hidden_bids,
        )

        case = SampleCase(
            case_id=upload_id,
            title=f"BYO Packet: {safe_name}",
            sla_priority="HIGH",
            claimant_or_entity=claimant_or_entity or "Customer Uploaded Packet",
            reference_number=upload_id.upper(),
            amount_usd=max(0.0, float(amount_usd)),
            packet_summary=dlp.scrubbed_text[:400],
            pdf_asset=pdf_path.name,
            page_png_assets=page_api_urls,
            expected_state="POLICY_BLOCKED_INJECTION" if inj.detected else "HITL_REVIEW_REQUIRED",
            is_adversarial_injection=inj.detected,
        )
        rec = UploadedPacketRecord(
            upload_id=upload_id,
            pack_id=pack_id,
            filename=safe_name,
            case=case,
            pdf_path=pdf_path,
            page_png_paths=page_png_paths,
            evidence=evidence,
            dlp_summary=dlp,
            injection_finding=inj,
        )
        with self._lock:
            self._packets[upload_id] = rec

        return {
            "kind": "packet",
            "upload_id": upload_id,
            "pack_id": pack_id,
            "filename": safe_name,
            "case_id": upload_id,
            "page_count": evidence.page_count,
            "bbox_count": len(evidence.bboxes),
            "bbox_source": evidence.bbox_source.value,
            "page_png_urls": page_api_urls,
            "dlp_summary": dlp.model_dump(),
            "injection_finding": inj.model_dump(),
            "preview_excerpt": dlp.scrubbed_text[:600],
        }
