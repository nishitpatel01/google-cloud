"""Declarative Pack Loader with SHA-256 MANIFEST verification for ACC-03."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.core.models import KBChunk


@dataclass(frozen=True)
class SampleTicket:
    ticket_id: str
    title: str
    channel: str
    customer_persona: str
    customer_message: str
    expected_routing: str
    expected_topics: list[str]
    expected_chunk_ids: list[str]
    image_asset: str = ""
    is_adversarial: bool = False
    is_policy_restricted: bool = False
    manual_cost_usd: float = 16.0
    reference_notes: str = ""


@dataclass(frozen=True)
class CoachScenario:
    scenario_id: str
    title: str
    topic: str
    mode: str
    difficulty: str
    persona_prompt: str
    opening_situation: str
    required_clause_ids: list[str]
    rubric_points: list[str]
    sample_strong_answer: str


@dataclass(frozen=True)
class PackDefinition:
    pack_id: str
    title: str
    industry: str
    persona: str
    tagline: str
    manual_ticket_cost_usd: float
    target_deflection_rate: float
    target_aht_reduction_rate: float
    public_data_badge: str
    real_public_share_pct: float
    supports_vision: bool
    topics: list[str]
    kb_chunks: list[KBChunk]
    tickets: list[SampleTicket]
    coach_scenarios: list[CoachScenario]
    manifest: dict[str, Any] = field(default_factory=dict)
    pack_dir: Path = Path(".")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def verify_pack_manifest(pack_dir: Path) -> dict[str, Any]:
    """Verify every file listed in corpus/MANIFEST.json matches its SHA-256 digest."""
    manifest_path = pack_dir / "corpus" / "MANIFEST.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing MANIFEST.json in {pack_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files", {})
    if not files:
        raise ValueError(f"Empty files map in {manifest_path}")
    for rel_path, expected_hash in files.items():
        target = (pack_dir / rel_path).resolve()
        if not str(target).startswith(str(pack_dir.resolve()) + "/"):
            raise ValueError(f"Manifest path escapes pack directory: {rel_path}")
        if not target.is_file():
            raise FileNotFoundError(f"Manifest target missing: {target}")
        actual = sha256_file(target)
        if actual != expected_hash:
            raise ValueError(
                f"SHA-256 mismatch for {rel_path}: expected {expected_hash[:12]}, got {actual[:12]}"
            )
    return manifest


def load_pack(pack_dir: Path) -> PackDefinition:
    pack_yaml = pack_dir / "pack.yaml"
    if not pack_yaml.is_file():
        raise FileNotFoundError(f"Missing pack.yaml in {pack_dir}")
    cfg = yaml.safe_load(pack_yaml.read_text(encoding="utf-8")) or {}
    manifest = verify_pack_manifest(pack_dir)

    chunks_raw = json.loads((pack_dir / "corpus" / "kb_chunks.json").read_text(encoding="utf-8"))
    chunks = [KBChunk(**item) for item in chunks_raw]

    tickets_raw = json.loads((pack_dir / "corpus" / "tickets.json").read_text(encoding="utf-8"))
    tickets = [SampleTicket(**item) for item in tickets_raw]

    coach_raw = json.loads((pack_dir / "corpus" / "coach_scenarios.json").read_text(encoding="utf-8"))
    coach_scenarios = [CoachScenario(**item) for item in coach_raw]

    return PackDefinition(
        pack_id=str(cfg["pack_id"]),
        title=str(cfg["title"]),
        industry=str(cfg["industry"]),
        persona=str(cfg["persona"]),
        tagline=str(cfg["tagline"]),
        manual_ticket_cost_usd=float(cfg.get("manual_ticket_cost_usd", 16.0)),
        target_deflection_rate=float(cfg.get("target_deflection_rate", 0.45)),
        target_aht_reduction_rate=float(cfg.get("target_aht_reduction_rate", 0.35)),
        public_data_badge=str(cfg.get("public_data_badge", "Real Public Knowledge Base")),
        real_public_share_pct=float(cfg.get("real_public_share_pct", 100.0)),
        supports_vision=bool(cfg.get("supports_vision", True)),
        topics=list(cfg.get("topics", [])),
        kb_chunks=chunks,
        tickets=tickets,
        coach_scenarios=coach_scenarios,
        manifest=manifest,
        pack_dir=pack_dir,
    )


class PackRegistry:
    """In-memory registry of all verified declarative support & coaching packs."""

    def __init__(self, packs_dir: Path) -> None:
        self._packs_dir = packs_dir
        self._packs: dict[str, PackDefinition] = {}
        self.reload()

    def reload(self) -> None:
        self._packs.clear()
        if not self._packs_dir.is_dir():
            return
        for child in sorted(self._packs_dir.iterdir()):
            if child.is_dir() and (child / "pack.yaml").is_file():
                pack = load_pack(child)
                self._packs[pack.pack_id] = pack

    def list_packs(self) -> list[PackDefinition]:
        return list(self._packs.values())

    def get_pack(self, pack_id: str) -> PackDefinition:
        if pack_id not in self._packs:
            raise KeyError(f"Unknown pack_id: {pack_id!r}")
        return self._packs[pack_id]

    def resolve_asset_path(self, pack_id: str, filename: str) -> Path:
        pack = self.get_pack(pack_id)
        safe_name = Path(filename).name
        if safe_name != filename or not safe_name:
            raise ValueError(f"Invalid asset filename: {filename!r}")
        assets_dir = (pack.pack_dir / "assets").resolve()
        target = (assets_dir / safe_name).resolve()
        if not str(target).startswith(str(assets_dir) + "/"):
            raise ValueError(f"Asset path escapes assets directory: {filename!r}")
        if not target.is_file():
            raise FileNotFoundError(f"Asset not found: {pack_id}/assets/{safe_name}")
        return target
