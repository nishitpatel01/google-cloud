"""Strict read-only GoogleSQL validator and dry-run byte-cap guard (Invariant I1)."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Tokens that are strictly forbidden in read-only Analyst SQL
FORBIDDEN_SQL_KEYWORDS: frozenset[str] = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "CREATE",
        "ALTER",
        "MERGE",
        "TRUNCATE",
        "GRANT",
        "REVOKE",
        "EXPORT",
        "LOAD",
        "CALL",
        "EXECUTE",
        "DECLARE",
        "SET",
        "BEGIN",
        "COMMIT",
        "ROLLBACK",
        "TRANSACTION",
        "ASSERT",
        "RAISE",
    }
)

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"(?:--|#).*?$", re.MULTILINE)
_SINGLE_QUOTE_RE = re.compile(r"'(?:\\.|[^'\\])*'")
_DOUBLE_QUOTE_RE = re.compile(r'"(?:\\.|[^"\\])*"')
_BACKTICK_IDENT_RE = re.compile(r"`([^`]+)`")
_WORD_RE = re.compile(r"\b[A-Z_][A-Z0-9_]*\b")


@dataclass(frozen=True)
class SQLGuardResult:
    valid: bool
    sanitized_sql: str
    referenced_tables: tuple[str, ...]
    uses_biglake_parquet: bool
    uses_bqml_ai: bool
    violations: tuple[str, ...]


def _strip_comments_and_literals(sql: str) -> str:
    """Remove comments and quoted string literals before keyword scanning."""
    no_block = _BLOCK_COMMENT_RE.sub(" ", sql)
    no_line = _LINE_COMMENT_RE.sub(" ", no_block)
    no_sq = _SINGLE_QUOTE_RE.sub(" '' ", no_line)
    no_dq = _DOUBLE_QUOTE_RE.sub(' "" ', no_sq)
    return no_dq


def validate_readonly_sql(
    sql: str,
    *,
    allowed_datasets: set[str] | frozenset[str] | None = None,
) -> SQLGuardResult:
    """Validate that SQL is strictly a single read-only SELECT/WITH query within allowed scope."""
    raw = (sql or "").strip()
    violations: list[str] = []

    if not raw:
        return SQLGuardResult(
            valid=False,
            sanitized_sql="",
            referenced_tables=(),
            uses_biglake_parquet=False,
            uses_bqml_ai=False,
            violations=("SQL query is empty",),
        )

    # Strip trailing semicolon only; reject embedded semicolons (multi-statement injection)
    trimmed = raw.rstrip(";").strip()
    stripped = _strip_comments_and_literals(trimmed)

    if ";" in stripped:
        violations.append("Multi-statement SQL (embedded ';') is forbidden in Analyst mode")

    upper = stripped.upper()
    words = _WORD_RE.findall(upper)
    if not words:
        violations.append("SQL contains no executable tokens")
    elif words[0] not in {"SELECT", "WITH"}:
        violations.append(
            f"Read-only Analyst SQL must begin with SELECT or WITH (found {words[0]!r})"
        )

    found_forbidden = sorted(w for w in set(words) if w in FORBIDDEN_SQL_KEYWORDS)
    if found_forbidden:
        violations.append(
            f"Forbidden mutating/DDL/DML SQL keywords detected: {', '.join(found_forbidden)}"
        )

    # Extract backticked table identifiers (project.dataset.table or dataset.table)
    refs = tuple(dict.fromkeys(_BACKTICK_IDENT_RE.findall(trimmed)))
    if allowed_datasets is not None:
        normalized_allowed = {d.strip().lower() for d in allowed_datasets if d.strip()}
        for ref in refs:
            parts = [p.strip().lower() for p in ref.split(".") if p.strip()]
            if len(parts) >= 2:
                ds_only = parts[-2]
                proj_ds = ".".join(parts[:-1])
                if ds_only not in normalized_allowed and proj_ds not in normalized_allowed:
                    violations.append(
                        f"Table reference `{ref}` is outside allowed datasets: {sorted(normalized_allowed)}"
                    )

    uses_biglake = any("biglake" in r.lower() or "parquet" in r.lower() for r in refs)
    uses_bqml_ai = bool(
        re.search(r"\b(?:AI|ML)\.[A-Z_]+\s*\(", upper)
    )

    return SQLGuardResult(
        valid=len(violations) == 0,
        sanitized_sql=trimmed,
        referenced_tables=refs,
        uses_biglake_parquet=uses_biglake,
        uses_bqml_ai=uses_bqml_ai,
        violations=tuple(violations),
    )


def validate_dry_run_bytes(
    estimated_bytes: int,
    max_bytes_billed: int,
) -> tuple[bool, str]:
    """Fail closed whenever BigQuery dry-run byte estimate exceeds the configured cap."""
    if estimated_bytes < 0:
        return False, f"Invalid negative dry-run byte estimate: {estimated_bytes}"
    if estimated_bytes > max_bytes_billed:
        est_mb = estimated_bytes / (1024 * 1024)
        cap_mb = max_bytes_billed / (1024 * 1024)
        return (
            False,
            f"Query scan estimate ({est_mb:.1f} MiB) exceeds MAX_BYTES_BILLED cap ({cap_mb:.1f} MiB). "
            "Add partition/date filters or select specific columns instead of SELECT *.",
        )
    return True, "OK"
