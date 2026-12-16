"""Thread-safe lazy GCP client pool for Vertex AI, BigQuery, Firestore, GCS & optional Secret Manager."""

from __future__ import annotations

import base64
import logging
import threading
import time
from typing import Any

import httpx

from app.core.config import MODEL_CATALOG, Settings

logger = logging.getLogger(__name__)


class GCPClientPool:
    """Lazily initializes and caches Google Cloud SDK clients per location/service."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._genai_clients: dict[str, Any] = {}
        self._bq: Any | None = None
        self._firestore: Any | None = None
        self._gcs: Any | None = None
        self._cached_token: str = ""
        self._cached_token_expiry: float = 0.0
        self._cached_maps_key: str | None = None

    def genai(self, *, location: str | None = None, model_id: str | None = None) -> Any:
        resolved_loc = location
        if not resolved_loc and model_id and model_id in MODEL_CATALOG:
            resolved_loc = MODEL_CATALOG[model_id].location
        resolved_loc = resolved_loc or "global"

        with self._lock:
            if resolved_loc not in self._genai_clients:
                from google import genai

                self._genai_clients[resolved_loc] = genai.Client(
                    vertexai=True,
                    project=self.settings.gcp_project_id,
                    location=resolved_loc,
                )
            return self._genai_clients[resolved_loc]

    def bigquery(self) -> Any:
        with self._lock:
            if self._bq is None:
                from google.cloud import bigquery

                self._bq = bigquery.Client(
                    project=self.settings.gcp_project_id,
                    location=self.settings.bq_location,
                )
            return self._bq

    def firestore(self) -> Any:
        with self._lock:
            if self._firestore is None:
                from google.cloud import firestore

                self._firestore = firestore.Client(
                    project=self.settings.gcp_project_id,
                    database=self.settings.firestore_database,
                )
            return self._firestore

    def storage(self) -> Any:
        with self._lock:
            if self._gcs is None:
                from google.cloud import storage

                self._gcs = storage.Client(project=self.settings.gcp_project_id)
            return self._gcs

    def adc_bearer_token(self) -> str:
        """Return a fresh cached OAuth2 ADC bearer token (empty string if unavailable)."""
        now = time.time()
        with self._lock:
            if self._cached_token and now < self._cached_token_expiry - 60.0:
                return self._cached_token
        try:
            import google.auth
            from google.auth.transport.requests import Request

            creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
            creds.refresh(Request())
            token = str(creds.token or "")
            with self._lock:
                self._cached_token = token
                self._cached_token_expiry = time.time() + 1800.0
            return token
        except Exception as exc:
            logger.warning("ADC bearer token unavailable: %s", exc)
            return ""

    def resolve_optional_maps_api_key(self) -> str:
        """Return optional MAPS_API_KEY from env or Secret Manager (never logged; empty uses ADC)."""
        with self._lock:
            if self._cached_maps_key is not None:
                return self._cached_maps_key

        direct = self.settings.maps_api_key.strip()
        if direct:
            with self._lock:
                self._cached_maps_key = direct
            return direct

        secret_name = self.settings.maps_api_key_secret_name.strip()
        if secret_name and self.settings.live_capable:
            token = self.adc_bearer_token()
            if token:
                try:
                    resource = (
                        secret_name
                        if secret_name.startswith("projects/")
                        else f"projects/{self.settings.gcp_project_id.strip()}/secrets/{secret_name}/versions/latest"
                    )
                    if "/versions/" not in resource:
                        resource = f"{resource}/versions/latest"
                    url = f"https://secretmanager.googleapis.com/v1/{resource}:access"
                    with httpx.Client(timeout=10.0) as hc:
                        resp = hc.get(url, headers={"Authorization": f"Bearer {token}"})
                        if resp.status_code == 200:
                            b64_data = str((resp.json().get("payload") or {}).get("data") or "")
                            decoded = base64.b64decode(b64_data).decode("utf-8").strip()
                            with self._lock:
                                self._cached_maps_key = decoded
                            return decoded
                except Exception as exc:
                    logger.warning("Optional Secret Manager lookup skipped (using ADC): %s", type(exc).__name__)

        with self._lock:
            self._cached_maps_key = ""
        return ""
