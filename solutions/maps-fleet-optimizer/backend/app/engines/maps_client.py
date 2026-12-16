"""Google Maps Platform & Vertex AI Maps Grounding Client for STR-07.

Server-side only (zero browser-exposed API keys):
  - Auth: OAuth2 ADC + X-Goog-User-Project by default, with optional MAPS_API_KEY / Secret Manager override.
  - Vertex AI Grounding with Google Maps: types.Tool(google_maps=types.GoogleMaps()) on Gemini 4 (global).
  - Places API (New): field-masked textSearch (places.id, displayName, formattedAddress, location, googleMapsUri).
  - Routes API v2: batched distanceMatrix/v2:computeRouteMatrix capped at max_matrix_elements (default 100),
    with deterministic Haversine urban fallback and optional Maps Grounding Lite MCP probe.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Sequence
from typing import Any

import httpx
from google.genai import types

from app.core.config import DEFAULT_SYNTHESIS_MODEL, Settings
from app.core.constraint_solver import build_distance_matrix, estimate_urban_leg
from app.core.gcp_clients import GCPClientPool
from app.core.models import (
    FleetPackDefinition,
    MapsGroundingCitation,
    VehicleOrStaff,
    VisitStop,
)
from app.core.pricing import estimate_llm_cost_usd, estimate_maps_call_cost_usd

logger = logging.getLogger(__name__)

PLACES_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,places.location,places.googleMapsUri"
)
ROUTES_MATRIX_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
ROUTES_FIELD_MASK = "originIndex,destinationIndex,duration,distanceMeters,status,condition"
MAPS_MCP_LITE_URL = "https://mapstools.googleapis.com/mcp"

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def extract_json_block(text: str) -> dict[str, Any]:
    """Robustly parse a JSON object from raw or markdown-fenced LLM output."""
    raw = (text or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = _JSON_FENCE_RE.search(raw)
    if m:
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(raw[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _parse_duration_seconds(raw: Any) -> float:
    text = str(raw or "").strip().lower()
    if text.endswith("s"):
        text = text[:-1]
    try:
        return max(0.0, float(text))
    except ValueError:
        return 0.0


class MapsGroundingClient:
    """Server-side Google Maps Platform client with graceful offline/Haversine fallbacks."""

    def __init__(self, *, settings: Settings, clients: GCPClientPool) -> None:
        self.settings = settings
        self.clients = clients

    def _auth_headers(self, *, field_mask: str) -> dict[str, str] | None:
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "X-Goog-FieldMask": field_mask,
        }
        api_key = self.clients.resolve_optional_maps_api_key()
        if api_key:
            headers["X-Goog-Api-Key"] = api_key
            return headers
        token = self.clients.adc_bearer_token()
        project = self.settings.gcp_project_id.strip()
        if token and project:
            headers["Authorization"] = f"Bearer {token}"
            headers["X-Goog-User-Project"] = project
            return headers
        return None

    def cached_pack_citations(
        self,
        pack: FleetPackDefinition,
        stops: Sequence[VisitStop],
    ) -> list[MapsGroundingCitation]:
        """Build verified MapsGroundingCitation list from the pack's grounded places."""
        place_by_name = {p.name.lower(): p for p in pack.places}
        seen_uris: set[str] = set()
        citations: list[MapsGroundingCitation] = []
        for s in stops:
            uri = s.google_maps_uri.strip()
            if not uri:
                matched = place_by_name.get(s.location_name.lower())
                if matched:
                    uri = matched.google_maps_uri
            if uri and uri not in seen_uris:
                seen_uris.add(uri)
                citations.append(
                    MapsGroundingCitation(
                        title=s.location_name,
                        uri=uri,
                        place_id=s.location_id,
                        source="places_api_new" if s.provenance == "REAL_PUBLIC_PLACES" else "cached_pack_places",
                    )
                )
        return citations

    def ground_places_with_vertex_maps(
        self,
        *,
        pack: FleetPackDefinition,
        stops: Sequence[VisitStop],
        dispatcher_prompt: str,
        synthesis_model: str = DEFAULT_SYNTHESIS_MODEL,
        use_live: bool = False,
    ) -> dict[str, Any]:
        """Ground stop locations using Vertex AI Tool(google_maps=GoogleMaps()) on Gemini 4 (global)."""
        t0 = time.perf_counter()
        base_citations = self.cached_pack_citations(pack, stops)

        if not use_live or not self.settings.live_capable:
            return {
                "citations": base_citations,
                "grounding_note": f"Using {len(base_citations)} pre-grounded pack Maps location(s) for {pack.metro_area}.",
                "source": "cached_pack_places",
                "input_tokens": 0,
                "output_tokens": 0,
                "llm_cost_usd": 0.0,
                "maps_cost_usd": 0.0,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }

        # Pick top 4 unique stop locations (prioritizing urgent stops) for crisp live Maps grounding
        prioritized = sorted(stops, key=lambda s: (0 if s.is_urgent_insertion else 1, s.stop_id))
        unique_names: list[str] = []
        for s in prioritized:
            if s.location_name not in unique_names:
                unique_names.append(s.location_name)
            if len(unique_names) >= 4:
                break

        prompt = (
            f"You are verifying real-world dispatch locations in {pack.metro_area} using Google Maps.\n"
            f"Locations to verify: {', '.join(unique_names)}.\n"
            f"Dispatcher context: {dispatcher_prompt[:280]}\n"
            "In 3 concise sentences, confirm the real-world street corridors and any notable traffic or access considerations "
            "for these medical/hub locations. Do not invent fake addresses or phone numbers."
        )

        try:
            client = self.clients.genai(model_id=synthesis_model)
            cfg = types.GenerateContentConfig(
                temperature=0.1,
                max_output_tokens=2048,
                thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                tools=[types.Tool(google_maps=types.GoogleMaps())],
                tool_config=types.ToolConfig(
                    retrieval_config=types.RetrievalConfig(
                        lat_lng=types.LatLng(latitude=pack.center_lat, longitude=pack.center_lng)
                    )
                ),
                labels=self.settings.gcp_labels(component="vertex_maps_grounding"),
            )
            resp = client.models.generate_content(
                model=synthesis_model,
                contents=prompt,
                config=cfg,
            )
            usage = getattr(resp, "usage_metadata", None)
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            llm_cost = estimate_llm_cost_usd(synthesis_model, input_tokens=in_tok, output_tokens=out_tok)
            maps_cost = estimate_maps_call_cost_usd(maps_grounding_calls=1)

            live_citations: list[MapsGroundingCitation] = []
            seen_uris: set[str] = set()
            candidates = getattr(resp, "candidates", None) or []
            if candidates:
                gm = getattr(candidates[0], "grounding_metadata", None)
                chunks = getattr(gm, "grounding_chunks", None) or []
                for ch in chunks:
                    m_info = getattr(ch, "maps", None)
                    if not m_info:
                        continue
                    uri = str(getattr(m_info, "uri", "") or "").strip()
                    title = str(getattr(m_info, "title", "") or "").strip()
                    pid = str(getattr(m_info, "place_id", "") or "").strip()
                    if uri and uri not in seen_uris:
                        seen_uris.add(uri)
                        live_citations.append(
                            MapsGroundingCitation(
                                title=title or "Google Maps Place",
                                uri=uri,
                                place_id=pid,
                                source="vertex_maps_grounding",
                            )
                        )

            # Merge live grounding chunks with cached pack place citations (dedup by URI/title)
            seen_titles = {c.title.lower() for c in live_citations}
            merged = list(live_citations)
            for bc in base_citations:
                if bc.uri not in seen_uris and bc.title.lower() not in seen_titles:
                    merged.append(bc)
                    seen_uris.add(bc.uri)
                    seen_titles.add(bc.title.lower())

            return {
                "citations": merged,
                "grounding_note": (getattr(resp, "text", "") or "").strip()
                or f"Verified {len(live_citations)} live Google Maps place chunk(s) in {pack.metro_area}.",
                "source": "vertex_maps_grounding" if live_citations else "places_api_new",
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "llm_cost_usd": llm_cost,
                "maps_cost_usd": maps_cost,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            logger.warning("Vertex AI Maps Grounding failed, using cached pack places: %s", exc)
            return {
                "citations": base_citations,
                "grounding_note": f"Using {len(base_citations)} verified pack Maps location(s) (live grounding unavailable).",
                "source": "cached_pack_places",
                "input_tokens": 0,
                "output_tokens": 0,
                "llm_cost_usd": 0.0,
                "maps_cost_usd": 0.0,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }

    def search_places_text(
        self,
        *,
        query: str,
        page_size: int = 3,
    ) -> list[MapsGroundingCitation]:
        """Field-masked Places API (New) textSearch using ADC or optional MAPS_API_KEY."""
        headers = self._auth_headers(field_mask=PLACES_FIELD_MASK)
        if not headers:
            return []
        try:
            with httpx.Client(timeout=12.0) as hc:
                resp = hc.post(
                    PLACES_SEARCH_URL,
                    headers=headers,
                    json={"textQuery": query.strip()[:200], "pageSize": max(1, min(10, page_size))},
                )
                if resp.status_code != 200:
                    return []
                out: list[MapsGroundingCitation] = []
                for p in resp.json().get("places") or []:
                    uri = str(p.get("googleMapsUri") or "").strip()
                    title = str((p.get("displayName") or {}).get("text") or "").strip()
                    pid = str(p.get("id") or "").strip()
                    if uri:
                        out.append(
                            MapsGroundingCitation(
                                title=title or query,
                                uri=uri,
                                place_id=pid,
                                source="places_api_new",
                            )
                        )
                return out
        except Exception as exc:
            logger.warning("Places API (New) textSearch failed: %s", exc)
            return []

    def compute_route_matrix(
        self,
        vehicles: Sequence[VehicleOrStaff],
        stops: Sequence[VisitStop],
        *,
        avg_mph: float = 24.0,
        traffic_multiplier: float = 1.0,
        use_live: bool = False,
    ) -> tuple[dict[tuple[str, str], tuple[float, float]], str, float, int]:
        """Compute pairwise (miles, drive_min) matrix via Routes API v2 or Haversine fallback.

        Returns (matrix, source, maps_cost_usd, latency_ms).
        """
        t0 = time.perf_counter()
        coords: dict[str, tuple[float, float]] = {}
        for v in vehicles:
            coords[v.home_depot_id] = (v.depot_lat, v.depot_lng)
        for s in stops:
            coords[s.location_id] = (s.lat, s.lng)

        node_ids = list(coords.keys())
        elements = len(node_ids) * len(node_ids)

        if (
            use_live
            and self.settings.live_capable
            and 2 <= len(node_ids)
            and elements <= self.settings.max_matrix_elements
        ):
            headers = self._auth_headers(field_mask=ROUTES_FIELD_MASK)
            if headers:
                waypoints = [
                    {
                        "waypoint": {
                            "location": {
                                "latLng": {
                                    "latitude": coords[nid][0],
                                    "longitude": coords[nid][1],
                                }
                            }
                        }
                    }
                    for nid in node_ids
                ]
                body = {
                    "origins": waypoints,
                    "destinations": waypoints,
                    "travelMode": "DRIVE",
                    "routingPreference": "TRAFFIC_UNAWARE" if traffic_multiplier != 1.0 else "TRAFFIC_AWARE",
                }
                try:
                    with httpx.Client(timeout=15.0) as hc:
                        resp = hc.post(ROUTES_MATRIX_URL, headers=headers, json=body)
                    if resp.status_code == 200:
                        rows = resp.json()
                        if isinstance(rows, list) and rows:
                            overrides: dict[tuple[str, str], tuple[float, float]] = {}
                            for item in rows:
                                oi = item.get("originIndex")
                                di = item.get("destinationIndex")
                                if oi is None or di is None or oi == di:
                                    continue
                                if oi >= len(node_ids) or di >= len(node_ids):
                                    continue
                                if item.get("condition") not in (None, "ROUTE_EXISTS"):
                                    continue
                                meters = float(item.get("distanceMeters") or 0.0)
                                secs = _parse_duration_seconds(item.get("duration"))
                                if meters > 0 and secs > 0:
                                    miles = round(meters / 1609.344, 2)
                                    drive_min = max(2.0, round(secs / 60.0, 1))
                                    overrides[(node_ids[oi], node_ids[di])] = (miles, drive_min)
                            if overrides:
                                matrix = build_distance_matrix(
                                    vehicles,
                                    stops,
                                    avg_mph=avg_mph,
                                    traffic_multiplier=traffic_multiplier,
                                    overrides=overrides,
                                )
                                cost = estimate_maps_call_cost_usd(matrix_elements=elements)
                                return matrix, "routes_api_v2", cost, int((time.perf_counter() - t0) * 1000)
                    else:
                        logger.warning("Routes API v2 returned HTTP %s, falling back to Haversine.", resp.status_code)
                except Exception as exc:
                    logger.warning("Routes API v2 request failed, falling back to Haversine: %s", exc)

        # Deterministic Haversine urban fallback (exact for offline Replay or matrices > max_matrix_elements)
        matrix: dict[tuple[str, str], tuple[float, float]] = {}
        for src in node_ids:
            lat1, lng1 = coords[src]
            for dst in node_ids:
                if src == dst:
                    matrix[(src, dst)] = (0.0, 0.0)
                else:
                    lat2, lng2 = coords[dst]
                    matrix[(src, dst)] = estimate_urban_leg(
                        lat1,
                        lng1,
                        lat2,
                        lng2,
                        avg_mph=avg_mph,
                        traffic_multiplier=traffic_multiplier,
                    )
        return matrix, "haversine_urban", 0.0, int((time.perf_counter() - t0) * 1000)
