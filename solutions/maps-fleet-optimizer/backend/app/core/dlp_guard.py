"""Google Cloud DLP PII / Patient MRN / Driver ID Scrubber with deterministic offline fallback."""

from __future__ import annotations

import logging
import re

from app.core.models import DLPFinding

logger = logging.getLogger(__name__)

_OFFLINE_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("US_SOCIAL_SECURITY_NUMBER", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN_REDACTED]"),
    ("EMAIL_ADDRESS", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[EMAIL_REDACTED]"),
    ("PHONE_NUMBER", re.compile(r"\b(?:\+1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}\b"), "[PHONE_REDACTED]"),
    ("PATIENT_MRN", re.compile(r"\b(?:MRN|PATIENT-ID)[-#:\s]*\d{5,10}\b", re.I), "[MRN_REDACTED]"),
    ("DRIVER_LICENSE_ID", re.compile(r"\b(?:CDL|DL-NUM|BADGE)[-#:\s]*\d{5,10}\b", re.I), "[DRIVER_ID_REDACTED]"),
    ("API_SECRET_TOKEN", re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{35})\b"), "[SECRET_REDACTED]"),
)


def scrub_text_offline(text: str) -> tuple[str, list[DLPFinding]]:
    """Deterministic regex fallback for offline Replay & zero-credential test environments."""
    scrubbed = text or ""
    findings: list[DLPFinding] = []
    for info_type, rx, token in _OFFLINE_PATTERNS:
        matches = rx.findall(scrubbed)
        if matches:
            scrubbed = rx.sub(token, scrubbed)
            findings.append(DLPFinding(info_type=info_type, count=len(matches), sample_masked=token))
    return scrubbed, findings


def scrub_text_dlp(
    text: str,
    *,
    project_id: str = "",
    use_cloud_dlp: bool = False,
) -> tuple[str, list[DLPFinding], str]:
    """Scrub PII/PHI/credentials via Google Cloud DLP when configured, else offline fallback."""
    if not text or not text.strip():
        return text, [], "none"

    if use_cloud_dlp and project_id.strip():
        try:
            from google.cloud import dlp_v2

            client = dlp_v2.DlpServiceClient()
            parent = f"projects/{project_id.strip()}/locations/global"
            inspect_config = {
                "info_types": [
                    {"name": "US_SOCIAL_SECURITY_NUMBER"},
                    {"name": "EMAIL_ADDRESS"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "PERSON_NAME"},
                    {"name": "CREDIT_CARD_NUMBER"},
                ]
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }
            response = client.deidentify_content(
                request={
                    "parent": parent,
                    "deidentify_config": deidentify_config,
                    "inspect_config": inspect_config,
                    "item": {"value": text},
                }
            )
            redacted = response.item.value or text
            counts: dict[str, int] = {}
            for summary in response.overview.transformation_summaries:
                itype = summary.info_type.name if summary.info_type else "PII"
                for res in summary.results:
                    if res.count:
                        counts[itype] = counts.get(itype, 0) + int(res.count)

            # Layer deterministic MRN/CDL/secret catch on top of Cloud DLP output
            redacted, extra = scrub_text_offline(redacted)
            findings = [
                DLPFinding(info_type=k, count=v, sample_masked=f"[{k}]")
                for k, v in counts.items()
            ]
            seen = {f.info_type for f in findings}
            for ef in extra:
                if ef.info_type not in seen:
                    findings.append(ef)
            return redacted, findings, "cloud_dlp"
        except Exception as exc:
            logger.warning("Cloud DLP unavailable, falling back to deterministic scrubber: %s", exc)

    redacted, findings = scrub_text_offline(text)
    return redacted, findings, "offline_fallback"
