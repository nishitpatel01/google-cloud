"""Cloud DLP PII/PHI/PAN/SSN/MRN redaction with deterministic offline fallback for ACC-01."""

from __future__ import annotations

import re

from app.core.models import DLPRedactionSummary

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("CREDIT_CARD_NUMBER", re.compile(r"\b(?:\d[ -]*?){13,16}\b")),
    ("US_SOCIAL_SECURITY_NUMBER", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("MEDICAL_RECORD_NUMBER", re.compile(r"\bMRN[-:\s#]*\d{6,10}\b", re.I)),
    ("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("PHONE_NUMBER", re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}\b")),
    ("BEARER_OR_API_KEY", re.compile(r"\b(?:sk-[A-Za-z0-9]{16,}|AIza[0-9A-Za-z_-]{20,}|ghp_[A-Za-z0-9]{20,})\b")),
)


def scrub_text_offline(text: str) -> DLPRedactionSummary:
    """Deterministic zero-credential PII/PHI/PAN/API-key redaction for offline & fallback paths."""
    scrubbed = text or ""
    found_types: list[str] = []
    count = 0

    for info_type, pat in _PII_PATTERNS:
        matches = pat.findall(scrubbed)
        if matches:
            count += len(matches)
            found_types.append(info_type)
            scrubbed = pat.sub(f"[{info_type}_REDACTED]", scrubbed)

    return DLPRedactionSummary(
        scrubbed_text=scrubbed,
        findings_count=count,
        info_types=found_types,
        engine_used="offline_deterministic",
    )


def scrub_text_with_dlp(
    text: str,
    *,
    project_id: str = "",
    use_cloud_dlp: bool = False,
) -> DLPRedactionSummary:
    """Redact PII/PHI/PAN via Google Cloud DLP when configured; fail-safe to deterministic scrubber."""
    if not text or not text.strip():
        return DLPRedactionSummary(scrubbed_text=text or "", findings_count=0)

    if use_cloud_dlp and project_id.strip():
        try:
            from google.cloud import dlp_v2

            client = dlp_v2.DlpServiceClient()
            parent = f"projects/{project_id.strip()}"
            info_types = [
                {"name": "EMAIL_ADDRESS"},
                {"name": "PHONE_NUMBER"},
                {"name": "US_SOCIAL_SECURITY_NUMBER"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "MEDICAL_RECORD_NUMBER"},
            ]
            resp = client.deidentify_content(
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
                    "item": {"value": text},
                },
                timeout=8.0,
            )
            overview = getattr(resp, "overview", None)
            summaries = getattr(overview, "transformation_summaries", []) if overview else []
            types_found: list[str] = []
            findings = 0
            for s in summaries:
                it = getattr(getattr(s, "info_type", None), "name", "")
                if it:
                    types_found.append(it)
                for res in getattr(s, "results", []):
                    findings += int(getattr(res, "count", 0) or 0)
            post = scrub_text_offline(resp.item.value)
            merged_types = list(dict.fromkeys(types_found + post.info_types))
            return DLPRedactionSummary(
                scrubbed_text=post.scrubbed_text,
                findings_count=findings + post.findings_count,
                info_types=merged_types,
                engine_used="cloud_dlp",
            )
        except Exception:
            pass

    return scrub_text_offline(text)
