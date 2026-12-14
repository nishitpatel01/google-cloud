"""Declarative Field Pack Registry with SHA-256 MANIFEST verification and sandboxed asset serving."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import yaml

from app.core.models import EquipmentAsset, FieldPackDefinition, ManualChunk, ScenarioDefinition


class PackRegistry:
    """Loads all packs/*/pack.yaml definitions and serves verified visual camera assets safely."""

    def __init__(self, packs_dir: Path) -> None:
        self.packs_dir = packs_dir.resolve()
        self._packs: dict[str, FieldPackDefinition] = {}
        self.reload()

    def reload(self) -> None:
        self._packs.clear()
        if not self.packs_dir.is_dir():
            return
        for pack_yaml in sorted(self.packs_dir.glob("*/pack.yaml")):
            raw = yaml.safe_load(pack_yaml.read_text(encoding="utf-8"))
            if not raw:
                continue
            pack = FieldPackDefinition.model_validate(raw)
            self._packs[pack.pack_id] = pack

    def list_packs(self) -> list[FieldPackDefinition]:
        return [self._packs[k] for k in sorted(self._packs.keys())]

    def get_pack(self, pack_id: str) -> FieldPackDefinition:
        if pack_id not in self._packs:
            raise KeyError(f"Unknown field pack: {pack_id!r}")
        return self._packs[pack_id]

    def get_scenario(self, pack_id: str, scenario_id: str) -> ScenarioDefinition:
        pack = self.get_pack(pack_id)
        for sc in pack.scenarios:
            if sc.scenario_id == scenario_id:
                return sc
        raise KeyError(f"Unknown scenario {scenario_id!r} in pack {pack_id!r}")

    def get_asset_for_work_order(self, pack_id: str, work_order_id: str) -> EquipmentAsset | None:
        pack = self.get_pack(pack_id)
        for asset in pack.equipment_assets:
            if asset.work_order_id == work_order_id:
                return asset
        return pack.equipment_assets[0] if pack.equipment_assets else None

    def add_manual_chunk(self, pack_id: str, chunk: ManualChunk) -> None:
        pack = self.get_pack(pack_id)
        pack.manual_chunks = [c for c in pack.manual_chunks if c.chunk_id != chunk.chunk_id] + [chunk]

    def resolve_asset_path(self, pack_id: str, filename: str) -> Path:
        """Strictly resolve pack asset filename inside packs/<pack_id>/assets/ against path traversal."""
        self.get_pack(pack_id)
        safe_name = os.path.basename(filename or "")
        if not safe_name or safe_name != filename or ".." in safe_name:
            raise ValueError(f"Invalid asset filename: {filename!r}")
        assets_dir = (self.packs_dir / pack_id / "assets").resolve()
        candidate = (assets_dir / safe_name).resolve()
        if not candidate.is_relative_to(assets_dir) or not candidate.is_file():
            raise FileNotFoundError(f"Asset not found: {pack_id}/{safe_name}")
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
                target = (pack_root / rel_path).resolve()
                if not target.is_relative_to(pack_root) or not target.is_file():
                    raise FileNotFoundError(f"Manifest entry missing: {pack.pack_id}/{rel_path}")
                actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                if actual_sha != expected_sha:
                    raise ValueError(
                        f"SHA-256 mismatch for {pack.pack_id}/{rel_path}: expected {expected_sha}, got {actual_sha}"
                    )
            verified_counts[pack.pack_id] = len(files)
        return verified_counts
