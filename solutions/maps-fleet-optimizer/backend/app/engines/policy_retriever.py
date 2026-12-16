"""BigQuery Hybrid Policy Retriever (gemini-embedding-2 3072-d + Lexical RRF k=60) for STR-07."""

from __future__ import annotations

import logging
import math
import re

from app.core.config import DEFAULT_EMBEDDING_MODEL, EMBEDDING_DIMENSION, Settings
from app.core.gcp_clients import GCPClientPool
from app.core.models import PolicyChunk
from app.packs.loader import PackRegistry

logger = logging.getLogger(__name__)
_WORD_RE = re.compile(r"[a-z0-9._-]{2,}")


def _tokenize(text: str) -> set[str]:
    return set(_WORD_RE.findall((text or "").lower()))


def _lexical_rank(query: str, chunks: list[PolicyChunk]) -> list[tuple[PolicyChunk, float]]:
    q_tokens = _tokenize(query)
    scored: list[tuple[PolicyChunk, float]] = []
    for ch in chunks:
        c_tokens = _tokenize(f"{ch.title} {ch.citation_code} {ch.content}")
        overlap = len(q_tokens & c_tokens)
        score = overlap / max(1, len(q_tokens))
        scored.append((ch, score))
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class PolicyRetriever:
    """Retrieves FMCSA/CMS/FDA regulatory clauses & SOPs via BigQuery Hybrid RRF or offline fallback."""

    def __init__(self, *, settings: Settings, registry: PackRegistry, clients: GCPClientPool) -> None:
        self.settings = settings
        self.registry = registry
        self.clients = clients

    def search_policies(
        self,
        *,
        pack_id: str,
        query: str,
        top_k: int = 4,
        use_live_bq: bool = False,
    ) -> tuple[list[PolicyChunk], str]:
        pack = self.registry.get_pack(pack_id)

        if use_live_bq and self.settings.live_capable:
            try:
                bq_chunks = self._search_bigquery_hybrid(pack_id=pack_id, query=query, top_k=top_k)
                if bq_chunks:
                    return bq_chunks, "bigquery_hybrid_rrf"
            except Exception as exc:
                logger.warning("BigQuery hybrid policy search failed, falling back to local pack: %s", exc)

        ranked = _lexical_rank(query, list(pack.policy_chunks))
        out: list[PolicyChunk] = []
        for idx, (ch, score) in enumerate(ranked[:top_k], start=1):
            rrf = round(1.0 / (60.0 + idx) + score * 0.05, 5)
            out.append(ch.model_copy(update={"score": rrf}))
        return out, "local_lexical_rrf"

    def _search_bigquery_hybrid(self, *, pack_id: str, query: str, top_k: int) -> list[PolicyChunk]:
        from google.cloud import bigquery
        from google.genai import types

        genai_client = self.clients.genai(location="global")
        emb_resp = genai_client.models.embed_content(
            model=DEFAULT_EMBEDDING_MODEL,
            contents=query,
            config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSION),
        )
        query_vec = list(emb_resp.embeddings[0].values)

        bq = self.clients.bigquery()
        table_fqn = f"`{self.settings.gcp_project_id}.{self.settings.bq_dataset}.policy_chunks`"
        sql = f"""
        SELECT chunk_id, pack_id, title, citation_code, source_name, source_url, provenance, content, embedding
        FROM {table_fqn}
        WHERE pack_id = @pack_id
        LIMIT 60
        """
        job_cfg = bigquery.QueryJobConfig(
            query_parameters=[bigquery.ScalarQueryParameter("pack_id", "STRING", pack_id)],
            maximum_bytes_billed=self.settings.max_bytes_billed,
            labels=self.settings.gcp_labels(component="policy_hybrid_rrf"),
        )
        rows = list(bq.query(sql, job_config=job_cfg).result(timeout=20.0))
        if not rows:
            return []

        chunks: list[PolicyChunk] = []
        vec_scores: dict[str, float] = {}
        for row in rows:
            ch = PolicyChunk(
                chunk_id=row["chunk_id"],
                pack_id=row["pack_id"],
                title=row["title"],
                citation_code=row["citation_code"],
                source_name=row["source_name"],
                source_url=row["source_url"] or "",
                provenance=row["provenance"],
                content=row["content"],
            )
            chunks.append(ch)
            emb = list(row["embedding"] or [])
            vec_scores[ch.chunk_id] = _cosine(query_vec, emb)

        vec_order = sorted(chunks, key=lambda c: vec_scores.get(c.chunk_id, 0.0), reverse=True)
        lex_order = [c for c, _ in _lexical_rank(query, chunks)]

        vec_rank = {c.chunk_id: i for i, c in enumerate(vec_order, start=1)}
        lex_rank = {c.chunk_id: i for i, c in enumerate(lex_order, start=1)}

        fused: list[PolicyChunk] = []
        for c in chunks:
            rrf_score = round(1.0 / (60.0 + vec_rank[c.chunk_id]) + 1.0 / (60.0 + lex_rank[c.chunk_id]), 5)
            fused.append(c.model_copy(update={"score": rrf_score}))
        fused.sort(key=lambda c: c.score, reverse=True)
        return fused[:top_k]
