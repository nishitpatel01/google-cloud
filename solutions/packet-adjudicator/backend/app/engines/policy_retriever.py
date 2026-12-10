"""BigQuery Hybrid Policy Search (gemini-embedding-2 Vector + Lexical RRF k=60) & Ledger Lookup."""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.config import DEFAULT_EMBEDDING_MODEL, EMBEDDING_DIMENSION, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import PolicyChunk, RetrievedPolicy
from app.packs.loader import PackDefinition

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}", re.I)


def _tokenize(text: str) -> set[str]:
    return {t.lower() for t in _TOKEN_RE.findall(text or "")}


def retrieve_policies_local(
    pack: PackDefinition,
    query_text: str,
    *,
    top_k: int = 6,
) -> list[RetrievedPolicy]:
    """Deterministic zero-credential lexical + keyword RRF policy retriever for Replay/offline tests."""
    q_tokens = _tokenize(query_text)
    scored: list[tuple[float, PolicyChunk]] = []

    for chunk in pack.policy_chunks:
        c_tokens = _tokenize(f"{chunk.doc_title} {chunk.section} {chunk.content}")
        kw_tokens = _tokenize(" ".join(chunk.keywords))
        overlap = len(q_tokens & c_tokens)
        kw_overlap = len(q_tokens & kw_tokens)
        score = overlap * 1.0 + kw_overlap * 2.5 + (0.4 if chunk.data_origin == "REAL_PUBLIC" else 0.5)
        scored.append((score, chunk))

    scored.sort(key=lambda pair: (-pair[0], pair[1].chunk_id))
    results: list[RetrievedPolicy] = []
    for rank, (_raw, chunk) in enumerate(scored[:top_k], start=1):
        rrf = round(1.0 / (60.0 + rank), 5)
        results.append(
            RetrievedPolicy(
                chunk=chunk,
                rrf_score=rrf,
                vector_rank=None,
                lexical_rank=rank,
            )
        )
    return results


def embed_query_vertex(
    query_text: str,
    *,
    clients: GCPClientPool,
) -> list[float]:
    """Generate a 3072-d gemini-embedding-2 vector via Vertex AI global endpoint."""
    from google.genai import types

    genai_client = clients.genai(location="global")
    resp = genai_client.models.embed_content(
        model=DEFAULT_EMBEDDING_MODEL,
        contents=query_text[:4000],
        config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
    )
    embeddings = getattr(resp, "embeddings", None) or []
    if not embeddings:
        raise RuntimeError("Vertex AI embed_content returned empty embeddings.")
    return [float(v) for v in embeddings[0].values]


def retrieve_policies_hybrid_bigquery(
    *,
    pack: PackDefinition,
    query_text: str,
    settings: Settings,
    clients: GCPClientPool,
    top_k: int = 6,
) -> list[RetrievedPolicy]:
    """Single-roundtrip BigQuery Hybrid Search (gemini-embedding-2 cosine + lexical RRF k=60)."""
    from google.cloud import bigquery

    try:
        q_vec = embed_query_vertex(query_text, clients=clients)
        q_tokens = sorted(_tokenize(query_text))[:24]
        bq = clients.bigquery()
        table_fqn = f"`{settings.gcp_project_id}.{settings.bq_dataset}.policy_chunks`"

        sql = f"""
        WITH base AS (
          SELECT
            chunk_id, pack_id, doc_title, section, source_name, source_url,
            license, topic, content, keywords, data_origin,
            CASE
              WHEN ARRAY_LENGTH(embedding) = ARRAY_LENGTH(@query_vec)
              THEN ML.DISTANCE(embedding, @query_vec, 'COSINE')
              ELSE 1.0
            END AS cosine_dist,
            (
              SELECT COUNT(1)
              FROM UNNEST(@query_tokens) AS tok
              WHERE STRPOS(LOWER(CONCAT(doc_title, ' ', section, ' ', content, ' ', ARRAY_TO_STRING(keywords, ' '))), tok) > 0
            ) AS lex_hits
          FROM {table_fqn}
          WHERE pack_id = @pack_id
        ),
        ranked AS (
          SELECT
            *,
            ROW_NUMBER() OVER (ORDER BY cosine_dist ASC, chunk_id ASC) AS vec_rank,
            ROW_NUMBER() OVER (ORDER BY lex_hits DESC, chunk_id ASC) AS lex_rank
          FROM base
        )
        SELECT
          chunk_id, pack_id, doc_title, section, source_name, source_url,
          license, topic, content, keywords, data_origin,
          vec_rank, lex_rank,
          (1.0 / (60.0 + vec_rank)) + (1.0 / (60.0 + lex_rank)) AS rrf_score
        FROM ranked
        ORDER BY rrf_score DESC, chunk_id ASC
        LIMIT @top_k
        """

        job_cfg = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("pack_id", "STRING", pack.pack_id),
                bigquery.ArrayQueryParameter("query_vec", "FLOAT64", q_vec),
                bigquery.ArrayQueryParameter("query_tokens", "STRING", q_tokens or ["policy"]),
                bigquery.ScalarQueryParameter("top_k", "INT64", int(top_k)),
            ],
            maximum_bytes_billed=settings.max_bytes_billed,
            labels=settings.gcp_labels(component="policy_rag"),
        )
        rows = list(bq.query(sql, job_config=job_cfg).result(timeout=20.0))
        if not rows:
            return retrieve_policies_local(pack, query_text, top_k=top_k)

        out: list[RetrievedPolicy] = []
        for r in rows:
            chunk = PolicyChunk(
                chunk_id=str(r["chunk_id"]),
                pack_id=str(r["pack_id"]),
                doc_title=str(r["doc_title"]),
                section=str(r["section"]),
                source_name=str(r["source_name"]),
                source_url=str(r["source_url"] or ""),
                license=str(r["license"] or "US Government Public Domain"),
                topic=str(r["topic"]),
                content=str(r["content"]),
                keywords=list(r["keywords"] or []),
                data_origin=str(r["data_origin"] or "REAL_PUBLIC"),
            )
            out.append(
                RetrievedPolicy(
                    chunk=chunk,
                    rrf_score=round(float(r["rrf_score"]), 5),
                    vector_rank=int(r["vec_rank"]),
                    lexical_rank=int(r["lex_rank"]),
                )
            )
        return out
    except Exception:
        return retrieve_policies_local(pack, query_text, top_k=top_k)


def lookup_ledger_records(
    *,
    pack: PackDefinition,
    case_id: str,
    settings: Settings,
    clients: GCPClientPool | None = None,
    use_bigquery: bool = False,
) -> list[dict[str, Any]]:
    """Fetch structured ledger corroboration records from BigQuery or local pack ledger."""
    if use_bigquery and clients is not None and settings.gcp_project_id.strip():
        try:
            from google.cloud import bigquery

            bq = clients.bigquery()
            table_fqn = f"`{settings.gcp_project_id}.{settings.bq_dataset}.transactions_ledger`"
            sql = f"""
            SELECT record_id, pack_id, case_id, entity_name, reference_code,
                   amount_usd, currency, event_date, status, metadata_json
            FROM {table_fqn}
            WHERE pack_id = @pack_id AND case_id = @case_id
            LIMIT 10
            """
            job_cfg = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("pack_id", "STRING", pack.pack_id),
                    bigquery.ScalarQueryParameter("case_id", "STRING", case_id),
                ],
                maximum_bytes_billed=settings.max_bytes_billed,
                labels=settings.gcp_labels(component="ledger_lookup"),
            )
            rows = list(bq.query(sql, job_config=job_cfg).result(timeout=15.0))
            if rows:
                out: list[dict[str, Any]] = []
                for r in rows:
                    meta = {}
                    try:
                        meta = json.loads(r["metadata_json"] or "{}")
                    except Exception:
                        meta = {}
                    out.append(
                        {
                            "record_id": str(r["record_id"]),
                            "entity_name": str(r["entity_name"]),
                            "reference_code": str(r["reference_code"]),
                            "amount_usd": float(r["amount_usd"] or 0.0),
                            "currency": str(r["currency"] or "USD"),
                            "event_date": str(r["event_date"] or ""),
                            "status": str(r["status"]),
                            "metadata": meta,
                        }
                    )
                return out
        except Exception:
            pass

    return [
        {
            "record_id": entry.record_id,
            "entity_name": entry.entity_name,
            "reference_code": entry.reference_code,
            "amount_usd": entry.amount_usd,
            "currency": entry.currency,
            "event_date": entry.event_date,
            "status": entry.status,
            "metadata": entry.metadata,
        }
        for entry in pack.ledger_entries
        if entry.case_id == case_id
    ]
