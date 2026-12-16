"""Declarative Fleet Pack Registry with SHA-256 MANIFEST verification."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import yaml

from app.core.models import (
    DispatchScenarioDefinition,
    FleetPackDefinition,
    PolicyChunk,
    VehicleOrStaff,
    VisitStop,
)


class PackRegistry:
    """Loads all packs/*/pack.yaml definitions and verifies SHA-256 MANIFEST.json integrity."""

    def __init__(self, packs_dir: Path) -> None:
        self.packs_dir = packs_dir.resolve()
        self._packs: dict[str, FleetPackDefinition] = {}
        self.reload()

    def reload(self) -> None:
        self._packs.clear()
        if not self.packs_dir.is_dir():
            return
        for pack_yaml in sorted(self.packs_dir.glob("*/pack.yaml")):
            raw = yaml.safe_load(pack_yaml.read_text(encoding="utf-8"))
            if not raw:
                continue
            pack = FleetPackDefinition.model_validate(raw)
            self._packs[pack.pack_id] = pack

    def list_packs(self) -> list[FleetPackDefinition]:
        return [self._packs[k] for k in sorted(self._packs.keys())]

    def get_pack(self, pack_id: str) -> FleetPackDefinition:
        if pack_id not in self._packs:
            raise KeyError(f"Unknown fleet pack: {pack_id!r}")
        return self._packs[pack_id]

    def get_scenario(self, pack_id: str, scenario_id: str) -> DispatchScenarioDefinition:
        pack = self.get_pack(pack_id)
        for sc in pack.scenarios:
            if sc.scenario_id == scenario_id:
                return sc
        raise KeyError(f"Unknown scenario {scenario_id!r} in pack {pack_id!r}")

    def resolve_scenario_inputs(
        self,
        pack_id: str,
        scenario_id: str,
    ) -> tuple[FleetPackDefinition, DispatchScenarioDefinition, list[VehicleOrStaff], list[VisitStop]]:
        """Resolve scenario-specific active vehicles (with overrides) and stops (incl. urgent stop)."""
        pack = self.get_pack(pack_id)
        sc = self.get_scenario(pack_id, scenario_id)

        veh_map = {v.vehicle_id: v for v in pack.vehicles}
        active_ids = sc.active_vehicle_ids or [v.vehicle_id for v in pack.vehicles]
        vehicles: list[VehicleOrStaff] = []
        for vid in active_ids:
            if vid not in veh_map:
                continue
            base_v = veh_map[vid]
            overrides = sc.vehicle_overrides.get(vid)
            if overrides:
                merged = base_v.model_dump()
                merged.update(overrides)
                vehicles.append(VehicleOrStaff.model_validate(merged))
            else:
                vehicles.append(base_v.model_copy(deep=True))

        stop_map = {s.stop_id: s for s in pack.stops}
        stop_ids = list(sc.stop_ids) if (sc.stop_ids or sc.urgent_stop is not None) else [s.stop_id for s in pack.stops]
        stops: list[VisitStop] = [stop_map[sid].model_copy(deep=True) for sid in stop_ids if sid in stop_map]
        if sc.urgent_stop is not None:
            stops.append(sc.urgent_stop.model_copy(deep=True))

        return pack, sc, vehicles, stops

    def add_policy_chunk(self, pack_id: str, chunk: PolicyChunk) -> None:
        pack = self.get_pack(pack_id)
        pack.policy_chunks = [c for c in pack.policy_chunks if c.chunk_id != chunk.chunk_id] + [chunk]

    def upsert_vehicles(self, pack_id: str, vehicles: list[VehicleOrStaff]) -> int:
        pack = self.get_pack(pack_id)
        by_id = {v.vehicle_id: v for v in pack.vehicles}
        for v in vehicles:
            by_id[v.vehicle_id] = v
        pack.vehicles = list(by_id.values())
        return len(vehicles)

    def upsert_stops(self, pack_id: str, stops: list[VisitStop]) -> int:
        pack = self.get_pack(pack_id)
        by_id = {s.stop_id: s for s in pack.stops}
        for s in stops:
            by_id[s.stop_id] = s
        pack.stops = list(by_id.values())
        return len(stops)

    def resolve_pack_file(self, pack_id: str, rel_filename: str) -> Path:
        """Strictly resolve a file inside packs/<pack_id>/ against path traversal."""
        self.get_pack(pack_id)
        cleaned = (rel_filename or "").replace("\\", "/")
        if not cleaned or cleaned.startswith("/") or ".." in cleaned.split("/"):
            raise ValueError(f"Invalid pack filename: {rel_filename!r}")
        pack_root = (self.packs_dir / pack_id).resolve()
        candidate = (pack_root / cleaned).resolve()
        if not candidate.is_relative_to(pack_root) or not candidate.is_file():
            raise FileNotFoundError(f"Pack file not found: {pack_id}/{cleaned}")
        return candidate

    def verify_manifests(self) -> dict[str, int]:
        """Verify SHA-256 checksums for every packs/<pack_id>/MANIFEST.json file."""
        verified_counts: dict[str, int] = {}
        for pack in self.list_packs():
            pack_root = (self.packs_dir / pack.pack_id).resolve()
            manifest_path = pack_root / "MANIFEST.json"
            if not manifest_path.is_file():
                raise FileNotFoundError(f"Missing MANIFEST.json for pack {pack.pack_id}")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            files = manifest.get("files") or {}
            if not files:
                raise ValueError(f"Empty MANIFEST.json for pack {pack.pack_id}")
            for rel_path, expected_sha in files.items():
                norm_rel = os.path.normpath(rel_path).replace("\\", "/")
                if norm_rel.startswith("..") or os.path.isabs(rel_path):
                    raise ValueError(f"Unsafe manifest path in {pack.pack_id}: {rel_path!r}")
                target = (pack_root / norm_rel).resolve()
                if not target.is_relative_to(pack_root) or not target.is_file():
                    raise FileNotFoundError(f"Manifest entry missing: {pack.pack_id}/{rel_path}")
                actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                if actual_sha != expected_sha:
                    raise ValueError(
                        f"SHA-256 mismatch for {pack.pack_id}/{rel_path}: expected {expected_sha}, got {actual_sha}"
                    )
            verified_counts[pack.pack_id] = len(files)
        return verified_counts
