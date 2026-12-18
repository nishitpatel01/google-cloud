"""Thread-safe lazy GCP client pool for Vertex AI, BigQuery, Firestore, GCS & Pub/Sub REST v1."""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
from typing import Any

import httpx

from app.core.config import MODEL_CATALOG, Settings

logger = logging.getLogger(__name__)


class GCPClientPool:
    """Lazily initializes and caches Google Cloud SDK clients and ADC bearer tokens."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._genai_clients: dict[str, Any] = {}
        self._bq: Any | None = None
        self._firestore: Any | None = None
        self._gcs: Any | None = None
        self._cached_token: str = ""
        self._cached_token_expiry: float = 0.0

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

    def auth_headers(self) -> dict[str, str]:
        """Return OAuth2 Authorization + X-Goog-User-Project headers for REST APIs (Vision, Pub/Sub)."""
        token = self.adc_bearer_token()
        if not token:
            return {}
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        proj = self.settings.gcp_project_id.strip()
        if proj:
            headers["X-Goog-User-Project"] = proj
        return headers

    def publish_pubsub_event(
        self,
        payload: dict[str, Any],
        *,
        topic_name: str | None = None,
        attributes: dict[str, str] | None = None,
    ) -> str:
        """Publish a compact JSON event via Pub/Sub REST v1 (zero extra SDK). Returns messageId or ''."""
        proj = self.settings.gcp_project_id.strip()
        topic = (topic_name or self.settings.pubsub_topic).strip()
        if not proj or not topic:
            return ""
        headers = self.auth_headers()
        if not headers:
            return ""
        data_b64 = base64.b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8")).decode("ascii")
        url = f"https://pubsub.googleapis.com/v1/projects/{proj}/topics/{topic}:publish"
        body: dict[str, Any] = {"messages": [{"data": data_b64}]}
        if attributes:
            body["messages"][0]["attributes"] = {str(k): str(v) for k, v in attributes.items()}
        try:
            with httpx.Client(timeout=8.0) as hc:
                resp = hc.post(url, headers=headers, json=body)
                if resp.status_code == 200:
                    ids = resp.json().get("messageIds") or []
                    return str(ids[0]) if ids else ""
                logger.warning("Pub/Sub publish returned HTTP %s: %s", resp.status_code, resp.text[:200])
        except Exception as exc:
            logger.warning("Pub/Sub publish failed (non-fatal): %s", exc)
        return ""
