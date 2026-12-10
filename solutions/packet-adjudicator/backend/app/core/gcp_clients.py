"""Lazy thread-safe Google Cloud client pool (BigQuery, Vertex AI GenAI, Firestore, GCS, Document AI)."""

from __future__ import annotations

import asyncio
import functools
import threading
from typing import Any, Callable, TypeVar

from app.core.config import Settings

T = TypeVar("T")


async def run_blocking(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Execute blocking Google Cloud SDK calls off the FastAPI/Uvicorn event loop."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, functools.partial(fn, *args, **kwargs))


class GCPClientPool:
    """Thread-safe lazy singleton cache for BigQuery, Vertex AI GenAI, Firestore, GCS & Document AI."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._lock = threading.Lock()
        self._bq: Any = None
        self._firestore: Any = None
        self._storage: Any = None
        self._docai_by_location: dict[str, Any] = {}
        self._genai_by_location: dict[str, Any] = {}

    def bigquery(self) -> Any:
        if self._bq is None:
            with self._lock:
                if self._bq is None:
                    from google.cloud import bigquery

                    self._bq = bigquery.Client(
                        project=self._settings.gcp_project_id or None,
                        location=self._settings.bq_location,
                    )
        return self._bq

    def genai(self, *, location: str = "global") -> Any:
        loc = (location or "global").strip()
        client = self._genai_by_location.get(loc)
        if client is None:
            with self._lock:
                client = self._genai_by_location.get(loc)
                if client is None:
                    from google import genai

                    client = genai.Client(
                        vertexai=True,
                        project=self._settings.gcp_project_id,
                        location=loc,
                    )
                    self._genai_by_location[loc] = client
        return client

    def firestore(self) -> Any:
        if self._firestore is None:
            with self._lock:
                if self._firestore is None:
                    from google.cloud import firestore

                    self._firestore = firestore.Client(
                        project=self._settings.gcp_project_id or None,
                        database=self._settings.firestore_database,
                    )
        return self._firestore

    def storage(self) -> Any:
        if self._storage is None:
            with self._lock:
                if self._storage is None:
                    from google.cloud import storage

                    self._storage = storage.Client(
                        project=self._settings.gcp_project_id or None
                    )
        return self._storage

    def documentai(self, *, location: str | None = None) -> Any:
        loc = (location or self._settings.docai_location or "us").strip().lower()
        client = self._docai_by_location.get(loc)
        if client is None:
            with self._lock:
                client = self._docai_by_location.get(loc)
                if client is None:
                    from google.api_core.client_options import ClientOptions
                    from google.cloud import documentai

                    client = documentai.DocumentProcessorServiceClient(
                        client_options=ClientOptions(
                            api_endpoint=f"{loc}-documentai.googleapis.com"
                        )
                    )
                    self._docai_by_location[loc] = client
        return client
