"""Declarative QC Pack Registry with SHA-256 MANIFEST verification and traversal-safe lookup."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import yaml

from app.core.models import (
    DefectTaxonomyItem,
    QCPackDefinition,
    QCScenarioDefinition,
    QualityThresholds,
    SpecChunk,
)


class PackRegistry:
    """Loads all packs/*/pack.yaml definitions and verifies SHA-256 MANIFEST.json integrity."""

    def __init__(self, packs_dir: Path) -> None:
        self.packs_dir = packs_dir.resolve()
        self._packs: dict[str, QCPackDefinition] = {}
        self.reload()

    def reload(self) -> None:
        self._packs.clear()
        if not self.packs_dir.is_dir():
            return
        for pack_yaml in sorted(self.packs_dir.glob("*/pack.yaml")):
            raw = yaml.safe_load(pack_yaml.read_text(encoding="utf-8"))
            if not raw:
                continue
            pack = QCPackDefinition.model_validate(raw)
            self._packs[pack.pack_id] = pack

    def list_packs(self) -> list[QCPackDefinition]:
        return [self._packs[k] for k in sorted(self._packs.keys())]

    def get_pack(self, pack_id: str) -> QCPackDefinition:
        if pack_id not in self._packs:
            raise KeyError(f"Unknown QC pack: {pack_id!r}")
        return self._packs[pack_id]

    def get_scenario(self, pack_id: str, scenario_id: str) -> QCScenarioDefinition:
        pack = self.get_pack(pack_id)
        for sc in pack.scenarios:
            if sc.scenario_id == scenario_id:
                return sc
        raise KeyError(f"Unknown scenario {scenario_id!r} in pack {pack_id!r}")

    def add_spec_chunk(self, pack_id: str, chunk: SpecChunk) -> None:
        pack = self.get_pack(pack_id)
        pack.spec_chunks = [c for c in pack.spec_chunks if c.chunk_id != chunk.chunk_id] + [chunk]

    def upsert_taxonomy(self, pack_id: str, items: list[DefectTaxonomyItem]) -> int:
        pack = self.get_pack(pack_id)
        by_code = {t.defect_code: t for t in pack.defect_taxonomy}
        for item in items:
            by_code[item.defect_code] = item
        pack.defect_taxonomy = list(by_code.values())
        return len(items)

    def update_quality_thresholds(self, pack_id: str, thresholds: QualityThresholds) -> None:
        pack = self.get_pack(pack_id)
        pack.quality_thresholds = thresholds

    def upsert_scenario(self, pack_id: str, scenario: QCScenarioDefinition) -> None:
        pack = self.get_pack(pack_id)
        pack.scenarios = [s for s in pack.scenarios if s.scenario_id != scenario.scenario_id] + [scenario]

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
