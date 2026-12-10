"""Security middleware: strict CSP, rate limiting, ES256 Cloud IAP JWT, and Model Armor REST v1."""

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

IAP_JWKS_URL = "https://www.gstatic.com/iap/verify/public_key-jwk"
IAP_ISSUER = "https://cloud.google.com/iap"


class PromptBlockedError(PermissionError):
    """Raised when Google Cloud Model Armor flags an uploaded packet or model output."""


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
    """Screen extracted PDF packet text or model responses via Google Cloud Model Armor REST v1."""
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
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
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
    """Fail-closed ES256 Google Cloud IAP JWT verifier."""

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
        )
        return dict(claims)


class SecurityMiddleware(BaseHTTPMiddleware):
    """Applies strict CSP headers, rate limiting (429), and optional fail-closed Cloud IAP (401)."""

    def __init__(self, app, *, settings: Settings) -> None:  # type: ignore[no-untyped-def]
        super().__init__(app)
        self._settings = settings
        self._limiter = SlidingWindowRateLimiter(settings.rate_limit_per_min)
        self._iap = IAPVerifier(settings.iap_expected_audience) if settings.require_iap_auth else None

    async def dispatch(self, request: Request, call_next) -> Response:  # type: ignore[no-untyped-def]
        path = request.url.path

        # 1. Fail-closed Cloud IAP verification on protected routes (skip health probe)
        if self._settings.require_iap_auth and path != "/api/v1/health":
            token = request.headers.get("X-Goog-IAP-JWT-Assertion", "").strip()
            if not token or self._iap is None:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Unauthorized: missing Cloud IAP JWT assertion."},
                )
            try:
                claims = self._iap.verify(token)
                request.state.iap_email = str(claims.get("email", ""))
            except Exception:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Unauthorized: invalid Cloud IAP JWT assertion."},
                )

        # 2. Per-client sliding-window rate limit on /api/ routes (skip health probe)
        if path.startswith("/api/") and path != "/api/v1/health":
            forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            client_ip = forwarded or (request.client.host if request.client else "unknown")
            if not self._limiter.allow(client_ip):
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Rate limit exceeded. Retry after 60 seconds."},
                )

        resp: Response = await call_next(request)
        resp.headers["Content-Security-Policy"] = STRICT_CSP_HEADER
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        return resp
