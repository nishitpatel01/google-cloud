"""Thread-safe lazy GCP client pool for Vertex AI (Global + Regional Live), BigQuery, Firestore & GCS."""

from __future__ import annotations

import threading
from typing import Any

from app.core.config import MODEL_CATALOG, Settings


class GCPClientPool:
    """Lazily initializes and caches Google Cloud SDK clients per location/service."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._genai_clients: dict[str, Any] = {}
        self._bq: Any | None = None
        self._firestore: Any | None = None
        self._gcs: Any | None = None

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

    def genai_live(self) -> Any:
        """Return Vertex AI GenAI client pinned to the Gemini Live API location (us-central1)."""
        return self.genai(location=self.settings.live_api_location)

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
