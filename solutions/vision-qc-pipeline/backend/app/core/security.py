"""Security middleware: strict CSP, Permissions-Policy, rate limiter, ES256 IAP & Model Armor v1."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Literal

import httpx
import jwt
from jwt import PyJWKClient
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.config import Settings

STRICT_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)

PERMISSIONS_POLICY_HEADER = "camera=(), microphone=(), geolocation=()"
IAP_JWKS_URL = "https://www.gstatic.com/iap/verify/public_key-jwk"
IAP_ISSUER = "https://cloud.google.com/iap"


class PromptBlockedError(PermissionError):
    """Raised when Google Cloud Model Armor flags an uploaded file or operator note."""


@dataclass(frozen=True)
class ModelArmorVerdict:
    checked: bool
    blocked: bool
    match_state: str
    template_id: str = ""
    detail: str = ""


def _get_adc_token() -> str:
    import google.auth
    from google.auth.transport.requests import Request as AuthRequest

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    if not creds.valid:
        creds.refresh(AuthRequest())
    if not creds.token:
        raise RuntimeError("Failed to obtain ADC OAuth2 token for Model Armor")
    return str(creds.token)


def screen_with_model_armor(
    *,
    settings: Settings,
    text: str,
    mode: Literal["user_prompt", "model_response"] = "user_prompt",
    raise_on_block: bool = True,
) -> ModelArmorVerdict:
    """Screen inspector prompts, notes, or uploaded files via Model Armor REST v1."""
    tpl = settings.model_armor_template_id.strip()
    project = settings.gcp_project_id.strip()
    if not tpl or not project:
        return ModelArmorVerdict(
            checked=False,
            blocked=False,
            match_state="NOT_CONFIGURED",
            detail="MODEL_ARMOR_TEMPLATE_ID or GCP_PROJECT_ID unset",
        )

    loc = settings.model_armor_location.strip() or "us-central1"
    action = "sanitizeUserPrompt" if mode == "user_prompt" else "sanitizeModelResponse"
    body_key = "userPromptData" if mode == "user_prompt" else "modelResponseData"
    url = (
        f"https://modelarmor.{loc}.rep.googleapis.com/v1/"
        f"projects/{project}/locations/{loc}/templates/{tpl}:{action}"
    )

    token = _get_adc_token()
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={body_key: {"text": (text or "")[:16000]}},
        )
    if resp.status_code >= 400:
        raise RuntimeError(f"Model Armor HTTP {resp.status_code}: {resp.text[:260]}")

    payload = resp.json()
    sanitization = payload.get("sanitizationResult", {})
    match_state = str(sanitization.get("filterMatchState", "NO_MATCH_FOUND"))
    blocked = match_state == "MATCH_FOUND"
    verdict = ModelArmorVerdict(
        checked=True,
        blocked=blocked,
        match_state=match_state,
        template_id=tpl,
        detail=f"Model Armor {action}: {match_state}",
    )
    if blocked and raise_on_block:
        raise PromptBlockedError(f"Blocked by Google Cloud Model Armor ({tpl}): {match_state}")
    return verdict


class SlidingWindowRateLimiter:
    """Thread-safe per-client sliding-window rate limiter."""

    def __init__(self, max_requests_per_min: int = 60) -> None:
        self._limit = max(1, int(max_requests_per_min))
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str) -> bool:
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            q = self._hits[client_key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self._limit:
                return False
            q.append(now)
            return True


class IAPVerifier:
    """Fail-closed ES256 Google Cloud IAP JWT verifier (rejects 'none' / unverified alg)."""

    def __init__(self, expected_audience: str) -> None:
        self._audience = expected_audience.strip()
        self._jwk_client = PyJWKClient(IAP_JWKS_URL)

    def verify(self, assertion_jwt: str) -> dict[str, object]:
        if not assertion_jwt or not self._audience:
            raise ValueError("Missing IAP assertion JWT or IAP_EXPECTED_AUDIENCE")
        signing_key = self._jwk_client.get_signing_key_from_jwt(assertion_jwt)
        claims = jwt.decode(
            assertion_jwt,
            signing_key.key,
            algorithms=["ES256"],
            audience=self._audience,
            issuer=IAP_ISSUER,
            options={"require": ["exp", "iat", "aud", "iss"]},
        )
        return dict(claims)


def apply_security_headers(response: Response, *, no_store: bool = False) -> Response:
    response.headers["Content-Security-Policy"] = STRICT_CSP_HEADER
    response.headers["Permissions-Policy"] = PERMISSIONS_POLICY_HEADER
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    if no_store and "Cache-Control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


class SecurityMiddleware(BaseHTTPMiddleware):
    """Applies strict CSP headers, rate limiting (429), and optional fail-closed Cloud IAP (401)."""

    def __init__(self, app, *, settings: Settings) -> None:
        super().__init__(app)
        self.settings = settings
        self.rate_limiter = SlidingWindowRateLimiter(settings.rate_limit_per_min)
        self.iap_verifier = IAPVerifier(settings.iap_expected_audience) if settings.require_iap_auth else None

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path
        is_api = path.startswith("/api/")
        if is_api and path != "/api/v1/health":
            if self.settings.require_iap_auth:
                assertion = request.headers.get("X-Goog-IAP-JWT-Assertion", "").strip()
                if not assertion or self.iap_verifier is None:
                    return apply_security_headers(
                        JSONResponse({"detail": "Cloud IAP authentication required"}, status_code=401),
                        no_store=True,
                    )
                try:
                    claims = self.iap_verifier.verify(assertion)
                    request.state.iap_email = str(claims.get("email") or "")
                except Exception:
                    return apply_security_headers(
                        JSONResponse({"detail": "Invalid Cloud IAP JWT assertion"}, status_code=401),
                        no_store=True,
                    )

            forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            client_key = forwarded or (request.client.host if request.client else "unknown")
            if not self.rate_limiter.allow(client_key):
                return apply_security_headers(
                    JSONResponse({"detail": "Rate limit exceeded; retry shortly"}, status_code=429),
                    no_store=True,
                )

        response = await call_next(request)
        return apply_security_headers(response, no_store=is_api)
