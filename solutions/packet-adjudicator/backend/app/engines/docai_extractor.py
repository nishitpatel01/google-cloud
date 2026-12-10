"""Document AI Layout Parser + Automatic PyMuPDF Normalized BBox Fallback & Hidden-Text Scanner."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pymupdf

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool
from app.core.hidden_text_guard import inspect_pdf_hidden_layers
from app.core.models import BBoxSource, ExtractedPacketEvidence, NormalizedBBox


def _clean_block_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _label_from_excerpt(excerpt: str, idx: int) -> str:
    cleaned = _clean_block_text(excerpt)
    if not cleaned:
        return f"Document Block #{idx}"
    # Use concise heading/prefix label (max 48 chars)
    first_chunk = cleaned.split(".")[0][:48].strip()
    return first_chunk or f"Document Block #{idx}"


def extract_pdf_with_pymupdf(
    pdf_path: Path,
    *,
    case_id: str,
    pack_id: str,
    page_png_assets: list[str] | None = None,
    photo_asset: str = "",
    audio_transcript: str = "",
    max_pages: int = 25,
) -> ExtractedPacketEvidence:
    """Single-pass O(W) PyMuPDF text + normalized [0..1] block bounding-box + hidden-layer extractor."""
    visible_lines: list[str] = []
    bboxes: list[NormalizedBBox] = []
    display_asset = (page_png_assets or [pdf_path.name])[0]

    # 1. Inspect hidden white-on-white or microscopic text layers first
    hidden_blocks, hidden_bboxes = inspect_pdf_hidden_layers(
        pdf_path,
        asset_name=display_asset,
        max_pages=max_pages,
    )
    hidden_set = {b.strip() for b in hidden_blocks if b.strip()}

    # 2. Extract visible structural blocks with exact normalized [0..1] coordinates
    with pymupdf.open(str(pdf_path)) as doc:
        page_count = min(len(doc), max_pages)
        for page_idx in range(page_count):
            page = doc[page_idx]
            pw = float(page.rect.width) or 1.0
            ph = float(page.rect.height) or 1.0
            raw_blocks = page.get_text("blocks")
            png_for_page = (
                page_png_assets[page_idx]
                if page_png_assets and page_idx < len(page_png_assets)
                else display_asset
            )
            block_seq = 0
            for blk in raw_blocks:
                bx0, by0, bx1, by1, txt, _bnum, btype = blk[:7]
                if btype != 0:
                    continue
                cleaned = _clean_block_text(str(txt))
                if len(cleaned) < 12:
                    continue
                # Exclude hidden white-on-white injection blocks from normal visible evidence
                if any(h and h in cleaned for h in hidden_set) and by0 > 690:
                    continue
                visible_lines.append(cleaned)
                block_seq += 1
                x1 = max(0.0, min(0.98, float(bx0) / pw))
                y1 = max(0.0, min(0.98, float(by0) / ph))
                x2 = max(x1 + 0.01, min(1.0, float(bx1) / pw))
                y2 = max(y1 + 0.01, min(1.0, float(by1) / ph))
                bboxes.append(
                    NormalizedBBox(
                        bbox_id=f"p{page_idx + 1}_b{block_seq:02d}",
                        asset_name=png_for_page,
                        page=page_idx + 1,
                        x1=round(x1, 4),
                        y1=round(y1, 4),
                        x2=round(x2, 4),
                        y2=round(y2, 4),
                        label=_label_from_excerpt(cleaned, block_seq),
                        text_excerpt=cleaned[:220],
                        bbox_source=BBoxSource.PDF_TEXT_LAYER,
                        severity="neutral",
                        is_hidden_text=False,
                    )
                )

    # Append hidden-text bounding boxes so UI can highlight hidden PDF injection traps in crimson
    bboxes.extend(hidden_bboxes)

    return ExtractedPacketEvidence(
        case_id=case_id,
        pack_id=pack_id,
        pdf_asset=pdf_path.name,
        page_png_assets=list(page_png_assets or []),
        photo_asset=photo_asset,
        audio_transcript=audio_transcript,
        extracted_text="\n".join(visible_lines),
        bbox_source=BBoxSource.PDF_TEXT_LAYER,
        bboxes=bboxes,
        hidden_text_blocks=hidden_blocks,
        page_count=max(1, page_count),
    )


def extract_packet_document(
    pdf_path: Path,
    *,
    case_id: str,
    pack_id: str,
    settings: Settings,
    clients: GCPClientPool | None = None,
    use_live_docai: bool = False,
    page_png_assets: list[str] | None = None,
    photo_asset: str = "",
    audio_transcript: str = "",
) -> ExtractedPacketEvidence:
    """Extract hierarchical text & normalized BBoxes via Document AI Layout Parser with PyMuPDF fallback.

    Document AI Layout Parser v1.0/v1.5 accurately parses multi-column tables and sections but can
    omit bounding polys on table/chunk blocks — in that case, PyMuPDF text-layer normalized BBoxes
    are seamlessly preserved (`bbox_source: documentai | pdf_text_layer | page`).
    """
    # Always extract PyMuPDF baseline first (gives O(W) hidden white-text scan + exact fallback BBoxes)
    base = extract_pdf_with_pymupdf(
        pdf_path,
        case_id=case_id,
        pack_id=pack_id,
        page_png_assets=page_png_assets,
        photo_asset=photo_asset,
        audio_transcript=audio_transcript,
        max_pages=settings.max_pdf_pages,
    )

    if not (use_live_docai and settings.docai_configured and clients is not None):
        return base

    try:
        from google.cloud import documentai

        docai_client = clients.documentai(location=settings.docai_location)
        processor_name = docai_client.processor_path(
            settings.gcp_project_id,
            settings.docai_location,
            settings.docai_processor_id,
        )
        raw_bytes = pdf_path.read_bytes()
        req = documentai.ProcessRequest(
            name=processor_name,
            raw_document=documentai.RawDocument(
                content=raw_bytes,
                mime_type="application/pdf",
            ),
        )
        result = docai_client.process_document(request=req, timeout=25.0)
        doc_proto = result.document

        # Extract Document AI Layout Parser structured chunks/blocks when present
        docai_text_parts: list[str] = []
        docai_bboxes: list[NormalizedBBox] = []
        display_asset = (page_png_assets or [pdf_path.name])[0]

        layout = getattr(doc_proto, "document_layout", None)
        blocks: list[Any] = list(getattr(layout, "blocks", []) or []) if layout else []

        def _walk_layout_blocks(node_list: list[Any]) -> None:
            for blk in node_list:
                tb = getattr(blk, "text_block", None)
                if tb is not None:
                    txt = _clean_block_text(getattr(tb, "text", "") or "")
                    if txt:
                        docai_text_parts.append(txt)
                    sub_blocks = list(getattr(tb, "blocks", []) or [])
                    if sub_blocks:
                        _walk_layout_blocks(sub_blocks)

        _walk_layout_blocks(blocks)

        # Also inspect page-level paragraphs if native bounding_poly normalized vertices exist
        for p_idx, page in enumerate(getattr(doc_proto, "pages", []) or [], start=1):
            png_for_page = (
                page_png_assets[p_idx - 1]
                if page_png_assets and (p_idx - 1) < len(page_png_assets)
                else display_asset
            )
            for b_idx, para in enumerate(getattr(page, "paragraphs", []) or [], start=1):
                poly = getattr(getattr(para, "layout", None), "bounding_poly", None)
                verts = list(getattr(poly, "normalized_vertices", []) or []) if poly else []
                if len(verts) < 2:
                    continue
                xs = [float(getattr(v, "x", 0.0) or 0.0) for v in verts]
                ys = [float(getattr(v, "y", 0.0) or 0.0) for v in verts]
                x1, x2 = max(0.0, min(xs)), min(1.0, max(xs))
                y1, y2 = max(0.0, min(ys)), min(1.0, max(ys))
                if x2 <= x1 or y2 <= y1:
                    continue
                anchor = getattr(getattr(para, "layout", None), "text_anchor", None)
                seg_text = ""
                if anchor and getattr(doc_proto, "text", ""):
                    segs = getattr(anchor, "text_segments", []) or []
                    seg_text = " ".join(
                        doc_proto.text[int(s.start_index) : int(s.end_index)] for s in segs
                    )
                cleaned = _clean_block_text(seg_text)
                if len(cleaned) < 10:
                    continue
                docai_bboxes.append(
                    NormalizedBBox(
                        bbox_id=f"docai_p{p_idx}_b{b_idx:02d}",
                        asset_name=png_for_page,
                        page=p_idx,
                        x1=round(x1, 4),
                        y1=round(y1, 4),
                        x2=round(x2, 4),
                        y2=round(y2, 4),
                        label=_label_from_excerpt(cleaned, b_idx),
                        text_excerpt=cleaned[:220],
                        bbox_source=BBoxSource.DOCUMENTAI,
                        severity="neutral",
                        is_hidden_text=False,
                    )
                )

        # Preserve hidden-text boxes from PyMuPDF scan alongside Document AI layout text/boxes
        hidden_only = [b for b in base.bboxes if b.is_hidden_text]
        merged_text = "\n".join(docai_text_parts) if docai_text_parts else base.extracted_text
        if docai_bboxes:
            return base.model_copy(
                update={
                    "extracted_text": merged_text,
                    "bbox_source": BBoxSource.DOCUMENTAI,
                    "bboxes": docai_bboxes + hidden_only,
                }
            )
        # Document AI Layout Parser succeeded for text/hierarchy; PyMuPDF provides normalized BBox coordinates
        return base.model_copy(
            update={
                "extracted_text": merged_text,
                "bbox_source": BBoxSource.PDF_TEXT_LAYER,
            }
        )
    except Exception:
        return base
