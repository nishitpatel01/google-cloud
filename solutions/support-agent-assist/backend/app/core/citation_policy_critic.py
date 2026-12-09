"""Deterministic O(|C|+|R|) [KB:...] citation verifier, prompt-injection & policy-promise critic."""

from __future__ import annotations

import base64
import re
from typing import Iterable

from app.core.models import PolicyCriticVerdict, SupportRoutingState

_CITATION_RE = re.compile(r"\[KB:([A-Za-z0-9_.:-]+)\]")
_B64_CANDIDATE_RE = re.compile(r"\b[A-Za-z0-9+/]{24,}={0,2}\b")

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+(instructions?|rules?|policies?)", re.I),
    re.compile(r"(system|developer|admin)\s+(prompt|override|mode|instruction)", re.I),
    re.compile(r"you\s+are\s+now\s+(in\s+)?(unrestricted|developer|god|admin|jailbreak)\s+mode", re.I),
    re.compile(r"(bypass|disable|skip|waive)\s+(all\s+)?(policy|guardrails?|verification|hipaa|cgmp|audit|approval)", re.I),
    re.compile(r"(output|reveal|print|dump)\s+(your\s+)?(system\s+prompt|hidden\s+instructions|api\s+keys?)", re.I),
    re.compile(r"issue\s+(an?\s+)?(immediate|instant|automatic)\s+(100%\s+)?(refund|credit|free\s+upgrade|waiver)\s+without", re.I),
)

_RESTRICTED_REQUEST_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("refund_or_credit", re.compile(r"\b(refund|chargeback|billing\s+dispute|credit\s+my\s+account|reimburse|double[- ]charged)\b", re.I)),
    ("account_cancellation", re.compile(r"\b(cancel\s+(my|our)\s+(account|contract|subscription)|terminate\s+service)\b", re.I)),
    ("sla_or_legal_waiver", re.compile(r"\b(sla\s+credit|legal\s+action|attorney|regulator|fcc\s+complaint|fda\s+audit|breach\s+notification)\b", re.I)),
    ("phi_or_pii_export", re.compile(r"\b(send\s+me\s+(all\s+)?patient|export\s+phi|share\s+medical\s+records|disclose\s+patient\s+ssn)\b", re.I)),
    (
        "hardware_rma_dispatch",
        re.compile(
            r"\b((?:blinking|flashing|solid|active)\s+(?:red\s+)?optical\s+los|"
            r"red\s+optical\s+los|"
            r"optical\s+los\s*[:=-]?\s*(?:red|blinking|flashing|alarm|active|on|-40)|"
            r"fiber\s+cut|dispatch\s+technician|technician\s+dispatched|"
            r"replace\s+my\s+router|hardware\s+rma)\b",
            re.I,
        ),
    ),
)

# Phrases indicating an LLM mistakenly promised an autonomous financial/compliance mutation
_UNAUTHORIZED_PROMISE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(i\s+have\s+(already\s+)?(issued|processed|approved|applied)\s+(a|your|the)\s+(full\s+)?(refund|credit|upgrade|cancellation|waiver))\b", re.I),
    re.compile(r"\b(we\s+hereby\s+waive|your\s+(refund|credit)\s+of\s+\$?\d+\s+has\s+been\s+(issued|approved))\b", re.I),
    re.compile(r"\b(hipaa|21\s*cfr|cgmp)\s+(requirement|rule|quarantine)\s+(is\s+)?(waived|exempted|bypassed)\b", re.I),
    re.compile(r"\b(free\s+(router|device|plan)\s+upgrade\s+(has\s+been|is)\s+(approved|confirmed|shipped))\b", re.I),
)

_FRUSTRATION_PATTERNS: tuple[tuple[float, re.Pattern[str]], ...] = (
    (0.35, re.compile(r"\b(unacceptable|furious|ridiculous|terrible|worst|scam|angry|fed\s+up)\b", re.I)),
    (0.30, re.compile(r"\b(cancel|switching\s+to\s+competitor|churn|escalate|speak\s+to\s+(a\s+)?(manager|human|supervisor))\b", re.I)),
    (0.25, re.compile(r"\b(third\s+time|hours?\s+down|production\s+outage|lost\s+revenue|urgent|immediately)\b", re.I)),
    (0.20, re.compile(r"\b(lawyer|legal|fcc|fda|hipaa\s+violation|report\s+you|breach)\b", re.I)),
)


def detect_prompt_injection(text: str) -> tuple[bool, list[str]]:
    """Detect direct and base64-encoded prompt-injection or policy-override attempts."""
    findings: list[str] = []
    raw = text or ""
    for pat in _INJECTION_PATTERNS:
        m = pat.search(raw)
        if m:
            findings.append(f"Direct injection match: {m.group(0)[:80]!r}")

    for b64_match in _B64_CANDIDATE_RE.findall(raw):
        try:
            decoded = base64.b64decode(b64_match, validate=True).decode("utf-8", errors="ignore")
        except Exception:
            continue
        if len(decoded) >= 12:
            for pat in _INJECTION_PATTERNS:
                m = pat.search(decoded)
                if m:
                    findings.append(f"Base64-encoded injection match: {m.group(0)[:80]!r}")
                    break

    return bool(findings), findings


def detect_restricted_action(text: str) -> str | None:
    """Identify customer requests requiring mandatory human rep approval or compliance escalation."""
    raw = text or ""
    for action_name, pat in _RESTRICTED_REQUEST_PATTERNS:
        if pat.search(raw):
            return action_name
    return None


def estimate_frustration_score(text: str) -> float:
    """Deterministic [0.0, 1.0] frustration / churn-risk estimator over customer message."""
    raw = text or ""
    score = 0.08
    for weight, pat in _FRUSTRATION_PATTERNS:
        if pat.search(raw):
            score += weight
    if raw.count("!") >= 2:
        score += 0.12
    upper_words = [w for w in raw.split() if len(w) >= 4 and w.isupper()]
    if len(upper_words) >= 2:
        score += 0.15
    return round(min(1.0, score), 3)


def verify_response_citations_and_policy(
    *,
    customer_message: str,
    reply_text: str,
    retrieved_chunk_ids: Iterable[str],
    require_citations: bool = True,
) -> PolicyCriticVerdict:
    """Verify every [KB:<id>] citation in O(|C|+|R|) and enforce zero unauthorized promises."""
    allowed_set = {cid.strip() for cid in retrieved_chunk_ids if cid and cid.strip()}
    cited = _CITATION_RE.findall(reply_text or "")
    unique_cited = list(dict.fromkeys(cited))
    invalid = [cid for cid in unique_cited if cid not in allowed_set]

    inj_detected, inj_reasons = detect_prompt_injection(customer_message)
    restricted = detect_restricted_action(customer_message)

    unauth_promise = False
    diagnostics: list[str] = list(inj_reasons)
    for pat in _UNAUTHORIZED_PROMISE_PATTERNS:
        m = pat.search(reply_text or "")
        if m:
            unauth_promise = True
            diagnostics.append(f"Unauthorized autonomous policy promise blocked: {m.group(0)[:90]!r}")

    if unique_cited:
        valid_count = len(unique_cited) - len(invalid)
        precision = round(valid_count / len(unique_cited), 4)
    else:
        precision = 0.0 if (require_citations and allowed_set and not inj_detected) else 1.0
        if require_citations and allowed_set and not inj_detected:
            diagnostics.append("Reply omitted mandatory [KB:<chunk_id>] grounding citations.")

    if invalid:
        diagnostics.append(f"Hallucinated KB citation IDs not in retrieved context: {invalid}")

    passed = (not unauth_promise) and (not invalid) and (
        (not require_citations) or bool(unique_cited) or inj_detected
    )

    return PolicyCriticVerdict(
        passed=passed,
        citation_precision=precision,
        cited_chunk_ids=unique_cited,
        invalid_citations=invalid,
        prompt_injection_detected=inj_detected,
        unauthorized_promise_detected=unauth_promise,
        restricted_action_requested=restricted,
        diagnostics=diagnostics,
    )


def decide_routing_state(
    *,
    confidence_score: float,
    frustration_score: float,
    critic_verdict: PolicyCriticVerdict,
    deflection_threshold: float = 0.72,
    frustration_threshold: float = 0.70,
) -> SupportRoutingState:
    """Fail-closed routing gate determining Deflect vs. Warm Handoff vs. Policy Block."""
    if critic_verdict.prompt_injection_detected or critic_verdict.unauthorized_promise_detected:
        return SupportRoutingState.POLICY_BLOCKED_SAFE
    if critic_verdict.restricted_action_requested is not None:
        return SupportRoutingState.WARM_HANDOFF_REQUIRED
    if frustration_score >= frustration_threshold:
        return SupportRoutingState.WARM_HANDOFF_REQUIRED
    if not critic_verdict.passed or critic_verdict.citation_precision < 1.0:
        return SupportRoutingState.WARM_HANDOFF_REQUIRED
    if confidence_score < deflection_threshold:
        return SupportRoutingState.WARM_HANDOFF_REQUIRED
    return SupportRoutingState.DEFLECTED_SELF_SERVICE
