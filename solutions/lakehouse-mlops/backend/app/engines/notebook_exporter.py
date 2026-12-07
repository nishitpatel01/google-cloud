"""Verified Colab Enterprise (.ipynb) Exporter for ACC-02 analytical queries."""

from __future__ import annotations

import re
from typing import Any

from app.core.models import AnalysisResult


def _sanitize_sql_for_notebook(sql: str, *, project_id: str | None = None) -> str:
    """Replace any concrete GCP project ID with a safe `{PROJECT_ID}` placeholder."""
    cleaned = (sql or "").strip()
    if project_id and project_id.strip():
        cleaned = cleaned.replace(f"`{project_id.strip()}.", "`{PROJECT_ID}.")
    # Also replace generic `<proj>.acc02_lakehouse_mlops` prefixes cleanly
    cleaned = re.sub(
        r"`[a-z0-9-]+\.(acc02_[a-z0-9_]+)\.",
        r"`{PROJECT_ID}.\1.",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def _md_cell(lines: list[str]) -> dict[str, Any]:
    return {
        "cell_type": "markdown",
        "metadata": {},
        "source": [ln if ln.endswith("\n") else f"{ln}\n" for ln in lines],
    }


def _code_cell(lines: list[str]) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "execution_count": None,
        "metadata": {},
        "outputs": [],
        "source": [ln if ln.endswith("\n") else f"{ln}\n" for ln in lines],
    }


def build_colab_notebook(
    result: AnalysisResult,
    *,
    pack_title: str,
    project_id_to_scrub: str | None = None,
) -> dict[str, Any]:
    """Generate a valid nbformat 4.5 Colab Enterprise .ipynb artifact from a verified AnalysisResult."""
    safe_sql = _sanitize_sql_for_notebook(result.final_sql, project_id=project_id_to_scrub)
    bytes_mb = (
        round(result.sql_telemetry.dry_run_bytes_processed / (1024 * 1024), 2)
        if result.sql_telemetry
        else 0.0
    )
    cache_hit = result.sql_telemetry.cache_hit if result.sql_telemetry else False
    grounded = (
        f"{result.critique.numeric_groundedness * 100:.0f}%"
        if result.critique
        else "N/A"
    )

    findings_md = [f"- {f}" for f in result.key_findings] or ["- See verified SQL table output below."]
    header_cell = _md_cell(
        [
            f"# ACC-02 Verified Lakehouse Analysis — {pack_title}",
            "",
            f"**Business Question:** {result.question}",
            "",
            f"- **Engine:** `{result.engine_id}` (`{result.synthesis_model}`, `{len(result.iterations)}` iteration(s))",
            f"- **SQL Dry-Run Scan:** `{bytes_mb} MiB` | **Cache Hit:** `{cache_hit}` | **Numeric Groundedness:** `{grounded}`",
            "",
            "## Verified Executive Narrative",
            result.narrative or "Run the SQL cell below to reproduce results.",
            "",
            "### Key Findings",
            *findings_md,
        ]
    )

    setup_cell = _code_cell(
        [
            "# 1. Configure your Google Cloud project & BigQuery client (Colab Enterprise / Jupyter)",
            "import os",
            "import pandas as pd",
            "import matplotlib.pyplot as plt",
            "from google.cloud import bigquery",
            "",
            'PROJECT_ID = os.environ.get("GCP_PROJECT_ID", "your-gcp-project-id")',
            "MAX_BYTES_BILLED = 100 * 1024 * 1024  # 100 MiB read-only safety ceiling",
            "client = bigquery.Client(project=PROJECT_ID)",
        ]
    )

    sql_cell = _code_cell(
        [
            "# 2. Execute dry-run validated, read-only GoogleSQL",
            f'SQL_TEMPLATE = """\n{safe_sql}\n"""',
            "sql = SQL_TEMPLATE.format(PROJECT_ID=PROJECT_ID)",
            "",
            "dry_cfg = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)",
            "est_bytes = client.query(sql, job_config=dry_cfg).total_bytes_processed",
            'print(f"Dry-run estimated scan: {est_bytes / (1024 * 1024):.2f} MiB")',
            "assert est_bytes <= MAX_BYTES_BILLED, f'Scan {est_bytes} exceeds cap {MAX_BYTES_BILLED}'",
            "",
            "exec_cfg = bigquery.QueryJobConfig(maximum_bytes_billed=MAX_BYTES_BILLED)",
            "df = client.query(sql, job_config=exec_cfg).to_dataframe()",
            "df.head(20)",
        ]
    )

    chart = result.chart_spec
    x_col = chart.x_key if chart else "label"
    y_col = chart.y_keys[0] if (chart and chart.y_keys) else "value"
    chart_title = (chart.title if chart else result.question[:60]).replace('"', "'")

    if chart and chart.chart_type == "line_forecast":
        viz_lines = [
            "# 3. Plot historical actuals and AI.FORECAST prediction interval",
            "fig, ax = plt.subplots(figsize=(10, 4.5))",
            f'x_col, y_col = "{x_col}", "{y_col}"',
            "if x_col in df.columns and y_col in df.columns:",
            '    ax.plot(df[x_col].astype(str), df[y_col], marker="o", linewidth=2, label="Actual / Forecast")',
            '    if "prediction_interval_lower_bound" in df.columns and "prediction_interval_upper_bound" in df.columns:',
            '        mask = df["prediction_interval_lower_bound"].notna()',
            '        ax.fill_between(df.loc[mask, x_col].astype(str), df.loc[mask, "prediction_interval_lower_bound"], df.loc[mask, "prediction_interval_upper_bound"], alpha=0.2, label="95% CI")',
            f'    ax.set_title("{chart_title}")',
            "    plt.xticks(rotation=45, ha='right')",
            "    ax.legend()",
            "    plt.tight_layout()",
            "    plt.show()",
        ]
    else:
        viz_lines = [
            "# 3. Visualize verified BigQuery results",
            "fig, ax = plt.subplots(figsize=(10, 4.5))",
            f'x_col, y_col = "{x_col}", "{y_col}"',
            "if x_col in df.columns and y_col in df.columns:",
            "    plot_df = df.head(15)",
            '    ax.bar(plot_df[x_col].astype(str), plot_df[y_col], color="#a34d30")',
            f'    ax.set_title("{chart_title}")',
            "    ax.set_ylabel(y_col)",
            "    plt.xticks(rotation=35, ha='right')",
            "    plt.tight_layout()",
            "    plt.show()",
        ]

    viz_cell = _code_cell(viz_lines)

    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python", "version": "3.12"},
            "colab": {"name": f"acc02_{result.pack_id}_{result.question_id}.ipynb"},
        },
        "cells": [header_cell, setup_cell, sql_cell, viz_cell],
    }
