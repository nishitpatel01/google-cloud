"""Dynamic BigQuery INFORMATION_SCHEMA + BigLake + metrics.yaml Schema Introspector."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import pyarrow.parquet as pq
import yaml

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool, run_blocking
from app.packs.loader import PackDefinition

_SAFE_DATASET_RE = re.compile(r"^[A-Za-z0-9_]{1,128}$")


@dataclass(frozen=True)
class ColumnSchema:
    name: str
    data_type: str
    is_nullable: bool = True


@dataclass(frozen=True)
class TableSchema:
    table_name: str
    table_type: str  # BASE TABLE | EXTERNAL (BigLake Parquet) | VIEW
    dataset_id: str
    columns: list[ColumnSchema] = field(default_factory=list)
    row_count_hint: int | None = None
    is_biglake_parquet: bool = False


@dataclass(frozen=True)
class SchemaSnapshot:
    dataset_id: str
    project_placeholder: str
    source: str  # live_information_schema | offline_pack_schema
    tables: list[TableSchema]
    metrics_glossary: dict[str, Any] = field(default_factory=dict)

    def to_prompt_text(self) -> str:
        """Render concise, high-signal DDL + metrics.yaml glossary for SQLAuthorAgent."""
        lines: list[str] = [
            f"DATASET: `{self.project_placeholder}.{self.dataset_id}`",
            "TABLES & COLUMNS:",
        ]
        for t in self.tables:
            badge = " [BIGLAKE EXTERNAL PARQUET]" if t.is_biglake_parquet else ""
            cols = ", ".join(f"{c.name}:{c.data_type}" for c in t.columns)
            rows_hint = f" (~{t.row_count_hint:,} rows)" if t.row_count_hint is not None else ""
            lines.append(
                f"- `{self.project_placeholder}.{self.dataset_id}.{t.table_name}` "
                f"({t.table_type}{badge}{rows_hint}): {cols}"
            )
        if self.metrics_glossary:
            lines.append("\nBUSINESS METRICS GLOSSARY & JOIN RULES (metrics.yaml):")
            lines.append(yaml.safe_dump(self.metrics_glossary, sort_keys=False).strip())
        return "\n".join(lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "source": self.source,
            "tables": [
                {
                    "table_name": t.table_name,
                    "table_type": t.table_type,
                    "dataset_id": t.dataset_id,
                    "is_biglake_parquet": t.is_biglake_parquet,
                    "row_count_hint": t.row_count_hint,
                    "columns": [
                        {"name": c.name, "data_type": c.data_type, "is_nullable": c.is_nullable}
                        for c in t.columns
                    ],
                }
                for t in self.tables
            ],
            "metrics_glossary": self.metrics_glossary,
        }


def _arrow_type_to_bq(t: Any) -> str:
    s = str(t).lower()
    if "int" in s:
        return "INT64"
    if "float" in s or "double" in s:
        return "FLOAT64"
    if "bool" in s:
        return "BOOL"
    if "date" in s:
        return "DATE"
    if "timestamp" in s:
        return "TIMESTAMP"
    return "STRING"


def _infer_json_columns(sample_row: dict[str, Any]) -> list[ColumnSchema]:
    cols: list[ColumnSchema] = []
    for k, v in sample_row.items():
        if isinstance(v, bool):
            dt = "BOOL"
        elif isinstance(v, int):
            dt = "INT64"
        elif isinstance(v, float):
            dt = "FLOAT64"
        elif isinstance(v, str) and re.match(r"^\d{4}-\d{2}-\d{2}$", v):
            dt = "DATE"
        else:
            dt = "STRING"
        cols.append(ColumnSchema(name=k, data_type=dt))
    return cols


class SchemaIntrospector:
    """Introspects live BigQuery INFORMATION_SCHEMA or offline curated pack schemas."""

    def __init__(self, settings: Settings, clients: GCPClientPool) -> None:
        self._settings = settings
        self._clients = clients

    def offline_schema_for_pack(
        self,
        pack: PackDefinition,
        *,
        dataset_override: str | None = None,
    ) -> SchemaSnapshot:
        """Build deterministic TableSchemas directly from curated Parquet & JSON corpus files."""
        ds = dataset_override or self._settings.bq_dataset
        proj = self._settings.gcp_project_id.strip() or "your-project"
        corpus = pack.pack_dir / "corpus"
        tables: list[TableSchema] = []

        if pack.pack_id == "retail_margin_demand":
            pq_path = corpus / "retail_order_items.parquet"
            if pq_path.exists():
                pf = pq.read_metadata(pq_path)
                pa_schema = pq.read_schema(pq_path)
                cols = [ColumnSchema(name=f.name, data_type=_arrow_type_to_bq(f.type)) for f in pa_schema]
                tables.append(
                    TableSchema(
                        table_name="retail_pos_biglake",
                        table_type="EXTERNAL",
                        dataset_id=ds,
                        columns=cols,
                        row_count_hint=pf.num_rows,
                        is_biglake_parquet=True,
                    )
                )
                tables.append(
                    TableSchema(
                        table_name="retail_order_items",
                        table_type="BASE TABLE",
                        dataset_id=ds,
                        columns=cols,
                        row_count_hint=pf.num_rows,
                    )
                )
            for fname, tname in (
                ("retail_products.json", "retail_products"),
                ("distribution_centers.json", "retail_distribution_centers"),
                ("retail_weekly_kpis.json", "retail_weekly_kpis"),
            ):
                p = corpus / fname
                if p.exists():
                    rows = json.loads(p.read_text(encoding="utf-8"))
                    if rows:
                        tables.append(
                            TableSchema(
                                table_name=tname,
                                table_type="BASE TABLE",
                                dataset_id=ds,
                                columns=_infer_json_columns(rows[0]),
                                row_count_hint=len(rows),
                            )
                        )
        elif pack.pack_id == "saas_churn_shapley_ct":
            pq_path = corpus / "churn_customers.parquet"
            if pq_path.exists():
                pf = pq.read_metadata(pq_path)
                pa_schema = pq.read_schema(pq_path)
                cols = [ColumnSchema(name=f.name, data_type=_arrow_type_to_bq(f.type)) for f in pa_schema]
                tables.append(
                    TableSchema(
                        table_name="churn_customers",
                        table_type="BASE TABLE",
                        dataset_id=ds,
                        columns=cols,
                        row_count_hint=pf.num_rows,
                    )
                )
        elif pack.pack_id == "cfo_variance_iceberg":
            pq_path = corpus / "cfo_quarterly_variance.parquet"
            if pq_path.exists():
                pf = pq.read_metadata(pq_path)
                pa_schema = pq.read_schema(pq_path)
                cols = [ColumnSchema(name=f.name, data_type=_arrow_type_to_bq(f.type)) for f in pa_schema]
                tables.append(
                    TableSchema(
                        table_name="cfo_edgar_filings_biglake",
                        table_type="EXTERNAL",
                        dataset_id=ds,
                        columns=cols,
                        row_count_hint=pf.num_rows,
                        is_biglake_parquet=True,
                    )
                )
                tables.append(
                    TableSchema(
                        table_name="cfo_quarterly_variance",
                        table_type="BASE TABLE",
                        dataset_id=ds,
                        columns=cols,
                        row_count_hint=pf.num_rows,
                    )
                )

        return SchemaSnapshot(
            dataset_id=ds,
            project_placeholder=proj,
            source="offline_pack_schema",
            tables=tables,
            metrics_glossary=pack.metrics_glossary,
        )

    def _query_live_information_schema(
        self,
        dataset_id: str,
        *,
        table_filter: set[str] | None,
        metrics_glossary: dict[str, Any],
    ) -> SchemaSnapshot:
        from google.cloud import bigquery

        if not _SAFE_DATASET_RE.match(dataset_id):
            raise ValueError(f"Invalid BigQuery dataset_id format: {dataset_id!r}")

        client = self._clients.bigquery()
        project_id = self._clients.project_id
        labels = self._settings.gcp_labels(component="schema_introspector")

        sql = f"""
        SELECT
          t.table_name,
          t.table_type,
          c.column_name,
          c.data_type,
          c.is_nullable
        FROM `{project_id}.{dataset_id}.INFORMATION_SCHEMA.TABLES` t
        JOIN `{project_id}.{dataset_id}.INFORMATION_SCHEMA.COLUMNS` c
          ON t.table_name = c.table_name
        ORDER BY t.table_name, c.ordinal_position
        """
        job_cfg = bigquery.QueryJobConfig(
            maximum_bytes_billed=50 * 1024 * 1024,
            labels=labels,
        )
        rows = list(client.query(sql, job_config=job_cfg).result())
        grouped: dict[str, tuple[str, list[ColumnSchema]]] = {}
        for r in rows:
            tname = str(r["table_name"])
            if table_filter and tname not in table_filter:
                continue
            ttype = str(r["table_type"])
            if tname not in grouped:
                grouped[tname] = (ttype, [])
            grouped[tname][1].append(
                ColumnSchema(
                    name=str(r["column_name"]),
                    data_type=str(r["data_type"]),
                    is_nullable=(str(r["is_nullable"]).upper() == "YES"),
                )
            )

        tables = [
            TableSchema(
                table_name=tname,
                table_type=ttype,
                dataset_id=dataset_id,
                columns=cols,
                is_biglake_parquet=(ttype == "EXTERNAL" or "biglake" in tname.lower()),
            )
            for tname, (ttype, cols) in grouped.items()
        ]
        return SchemaSnapshot(
            dataset_id=dataset_id,
            project_placeholder=project_id,
            source="live_information_schema",
            tables=tables,
            metrics_glossary=metrics_glossary,
        )

    async def introspect(
        self,
        pack: PackDefinition,
        *,
        dataset_override: str | None = None,
        live: bool = False,
    ) -> SchemaSnapshot:
        """Introspect live BigQuery INFORMATION_SCHEMA when live=True, else offline curated schema."""
        target_ds = (dataset_override or self._settings.bq_dataset).strip()
        if not live or not self._settings.live_capable:
            return self.offline_schema_for_pack(pack, dataset_override=target_ds)

        table_filter = set(pack.primary_tables) if not dataset_override else None
        try:
            snap = await run_blocking(
                self._query_live_information_schema,
                target_ds,
                table_filter=table_filter,
                metrics_glossary=pack.metrics_glossary,
            )
            if snap.tables:
                return snap
        except Exception:
            if dataset_override:
                raise
        return self.offline_schema_for_pack(pack, dataset_override=target_ds)
