"""BigQuery Hybrid Vector (gemini-embedding-2) + Lexical RRF Retriever with offline fallback."""

from __future__ import annotations

import math
import re
from typing import Any

from app.core.config import DEFAULT_EMBEDDING_MODEL, Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.core.models import KBChunk, RetrievedChunk
from app.packs.loader import PackDefinition

_TOKEN_RE = re.compile(r"[a-z0-9_.-]{2,}")
_STOPWORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "your", "have", "what",
        "are", "can", "you", "our", "how", "why", "please", "into", "about", "been",
        "they", "their", "would", "could", "should", "will", "just", "than", "then",
    }
)


def _tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN_RE.findall((text or "").lower()) if t not in _STOPWORDS]


def _lexical_score(query_tokens: list[str], chunk: KBChunk) -> float:
    if not query_tokens:
        return 0.0
    haystack = " ".join(
        [
            chunk.chunk_id,
            chunk.doc_title,
            chunk.section,
            chunk.topic,
            " ".join(chunk.keywords),
            chunk.content,
        ]
    ).lower()
    hay_tokens = set(_tokenize(haystack))
    kw_set = {k.lower() for k in chunk.keywords}

    hits = 0.0
    for tok in set(query_tokens):
        if tok in kw_set:
            hits += 2.2
        elif tok in hay_tokens:
            hits += 1.0
        elif len(tok) >= 4 and tok in haystack:
            hits += 0.65
    return round(hits / max(1.0, math.sqrt(len(set(query_tokens)) + 1.0)), 4)


def retrieve_offline_lexical(
    pack: PackDefinition,
    query: str,
    *,
    top_k: int = 5,
    extra_chunks: list[KBChunk] | None = None,
) -> list[RetrievedChunk]:
    """Deterministic zero-credential lexical + keyword ranking for Replay & baseline paths."""
    q_tokens = _tokenize(query)
    pool = list(pack.kb_chunks) + list(extra_chunks or [])
    scored: list[tuple[float, KBChunk]] = []
    for chunk in pool:
        sc = _lexical_score(q_tokens, chunk)
        scored.append((sc, chunk))
    scored.sort(key=lambda x: (-x[0], x[1].chunk_id))

    out: list[RetrievedChunk] = []
    for rank, (lex, ch) in enumerate(scored[: max(1, top_k)], start=1):
        rrf = round(1.0 / (60.0 + rank), 5)
        out.append(
            RetrievedChunk(
                chunk_id=ch.chunk_id,
                doc_title=ch.doc_title,
                section=ch.section,
                source_name=ch.source_name,
                topic=ch.topic,
                snippet=ch.content[:900],
                vector_score=0.0,
                lexical_score=lex,
                rrf_score=rrf,
            )
        )
    return out


class HybridKBRetriever:
    """BigQuery Hybrid Search (gemini-embedding-2 3072-d cosine + lexical RRF k=60)."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients

    def _embed_query_sync(self, query_text: str) -> list[float]:
        # gemini-embedding-2 is served on Vertex AI location="global"
        client = self._clients.genai(location="global")
        resp = client.models.embed_content(
            model=DEFAULT_EMBEDDING_MODEL,
            contents=query_text[:4000],
        )
        embs = getattr(resp, "embeddings", None) or []
        if not embs or not getattr(embs[0], "values", None):
            raise RuntimeError("Empty embedding vector returned by gemini-embedding-2")
        return [float(x) for x in embs[0].values]

    def _query_bq_vector_sync(
        self,
        *,
        pack_id: str,
        query_vec: list[float],
        top_k: int,
    ) -> list[dict[str, Any]]:
        from google.cloud import bigquery

        bq = self._clients.bigquery()
        table_fqn = f"`{self._settings.gcp_project_id}.{self._settings.bq_dataset}.kb_chunks`"
        sql = f"""
        SELECT
          chunk_id,
          doc_title,
          section,
          source_name,
          topic,
          content,
          keywords,
          1.0 - ML.DISTANCE(embedding, @query_vec, 'COSINE') AS vector_score
        FROM {table_fqn}
        WHERE pack_id = @pack_id
          AND ARRAY_LENGTH(embedding) = ARRAY_LENGTH(@query_vec)
        ORDER BY vector_score DESC
        LIMIT @top_k
        """
        job_cfg = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("pack_id", "STRING", pack_id),
                bigquery.ArrayQueryParameter("query_vec", "FLOAT64", query_vec),
                bigquery.ScalarQueryParameter("top_k", "INT64", max(top_k * 2, 8)),
            ],
            maximum_bytes_billed=self._settings.max_bytes_billed,
            labels=self._settings.gcp_labels(component="hybrid_kb_search"),
        )
        rows = bq.query(sql, job_config=job_cfg).result()
        return [dict(r.items()) for r in rows]

    async def retrieve(
        self,
        *,
        pack: PackDefinition,
        query: str,
        top_k: int = 5,
        live: bool = True,
        extra_chunks: list[KBChunk] | None = None,
    ) -> tuple[list[RetrievedChunk], str]:
        """Return (ranked RetrievedChunks, backend_tag). Fuses dense BQ vectors + lexical via RRF."""
        lex_ranked = retrieve_offline_lexical(
            pack, query, top_k=max(top_k * 2, 10), extra_chunks=extra_chunks
        )
        if not live or not self._settings.live_capable:
            return lex_ranked[:top_k], "offline_lexical_rrf"

        try:
            q_vec = await run_blocking(self._embed_query_sync, query)
            vec_rows = await run_blocking(
                self._query_bq_vector_sync,
                pack_id=pack.pack_id,
                query_vec=q_vec,
                top_k=max(top_k * 2, 8),
            )
            if not vec_rows:
                return lex_ranked[:top_k], "offline_lexical_fallback"

            # Reciprocal Rank Fusion (k=60) combining BigQuery vector rank + lexical rank
            lex_rank_map = {ch.chunk_id: (idx + 1, ch) for idx, ch in enumerate(lex_ranked)}
            vec_rank_map = {str(r["chunk_id"]): (idx + 1, r) for idx, r in enumerate(vec_rows)}
            all_ids = list(dict.fromkeys(list(vec_rank_map.keys()) + list(lex_rank_map.keys())))

            fused: list[RetrievedChunk] = []
            for cid in all_ids:
                rrf = 0.0
                v_score = 0.0
                l_score = 0.0
                if cid in vec_rank_map:
                    v_rank, v_row = vec_rank_map[cid]
                    v_score = round(max(0.0, float(v_row.get("vector_score") or 0.0)), 4)
                    rrf += 1.0 / (60.0 + v_rank)
                else:
                    v_row = None

                if cid in lex_rank_map:
                    l_rank, l_ch = lex_rank_map[cid]
                    l_score = l_ch.lexical_score
                    rrf += 1.0 / (60.0 + l_rank)
                else:
                    l_ch = None

                if v_row is not None:
                    fused.append(
                        RetrievedChunk(
                            chunk_id=cid,
                            doc_title=str(v_row["doc_title"]),
                            section=str(v_row["section"]),
                            source_name=str(v_row["source_name"]),
                            topic=str(v_row["topic"]),
                            snippet=str(v_row["content"])[:900],
                            vector_score=v_score,
                            lexical_score=l_score,
                            rrf_score=round(rrf, 5),
                        )
                    )
                elif l_ch is not None:
                    fused.append(l_ch.model_copy(update={"rrf_score": round(rrf, 5)}))

            fused.sort(key=lambda x: (-x.rrf_score, -x.vector_score, x.chunk_id))
            return fused[:top_k], "bigquery_hybrid_vector_rrf"
        except Exception:
            return lex_ranked[:top_k], "offline_lexical_fallback"
