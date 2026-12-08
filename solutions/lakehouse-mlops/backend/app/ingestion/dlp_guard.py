"""Cloud DLP PII inspection & redaction guard with deterministic offline fallback."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.config import Settings
from app.core.gcp_clients import GCPClientPool

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("US_SOCIAL_SECURITY_NUMBER", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("PHONE_NUMBER", re.compile(r"\b(?:\+1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b")),
    ("CREDIT_CARD_NUMBER", re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b")),
    ("GCP_API_KEY", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
)


@dataclass(frozen=True)
class DLPRedactionResult:
    redacted_text: str
    findings_by_type: dict[str, int]
    total_findings: int
    engine: str  # cloud_dlp | deterministic_offline


def redact_pii_offline(text: str) -> DLPRedactionResult:
    """Deterministic zero-credential PII scrubber for offline / Replay ingestion previews."""
    redacted = text or ""
    counts: dict[str, int] = {}
    for info_type, pattern in _PII_PATTERNS:
        matches = pattern.findall(redacted)
        if matches:
            counts[info_type] = len(matches)
            redacted = pattern.sub(f"[{info_type}_REDACTED]", redacted)
    return DLPRedactionResult(
        redacted_text=redacted,
        findings_by_type=counts,
        total_findings=sum(counts.values()),
        engine="deterministic_offline",
    )


def inspect_and_redact_text(
    text: str,
    *,
    settings: Settings,
    clients: GCPClientPool,
    use_cloud_dlp: bool = False,
) -> DLPRedactionResult:
    """Deidentify sensitive PII via Cloud DLP in Live mode, falling back cleanly offline."""
    if not use_cloud_dlp or not settings.live_capable or not (text or "").strip():
        return redact_pii_offline(text)

    try:
        dlp = clients.dlp()
        parent = f"projects/{clients.project_id}/locations/global"
        info_types = [{"name": name} for name, _ in _PII_PATTERNS]
        inspect_resp = dlp.inspect_content(
            request={
                "parent": parent,
                "inspect_config": {"info_types": info_types, "include_quote": False},
                "item": {"value": text[:40_000]},
            }
        )
        counts: dict[str, int] = {}
        for f in inspect_resp.result.findings:
            t = str(f.info_type.name)
            counts[t] = counts.get(t, 0) + 1

        deid_resp = dlp.deidentify_content(
            request={
                "parent": parent,
                "inspect_config": {"info_types": info_types},
                "deidentify_config": {
                    "info_type_transformations": {
                        "transformations": [
                            {
                                "primitive_transformation": {
                                    "replace_with_info_type_config": {}
                                }
                            }
                        ]
                    }
                },
                "item": {"value": text[:40_000]},
            }
        )
        return DLPRedactionResult(
            redacted_text=str(deid_resp.item.value),
            findings_by_type=counts,
            total_findings=sum(counts.values()),
            engine="cloud_dlp",
        )
    except Exception:
        return redact_pii_offline(text)
