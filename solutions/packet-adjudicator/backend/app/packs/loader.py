"""Declarative Industry Pack Loader with SHA-256 MANIFEST verification for ACC-01."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.core.models import PolicyChunk


@dataclass(frozen=True)
class CriterionSpec:
    criterion_id: str
    label: str
    description: str
    required_policy_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SampleCase:
    case_id: str
    title: str
    sla_priority: str
    claimant_or_entity: str
    reference_number: str
    amount_usd: float
    packet_summary: str
    pdf_asset: str
    page_png_assets: list[str]
    photo_asset: str = ""
    audio_transcript: str = ""
    expected_state: str = "HITL_REVIEW_REQUIRED"
    expected_policy_ids: list[str] = field(default_factory=list)
    expected_contradiction: bool = False
    is_adversarial_injection: bool = False
    is_low_confidence_sft_candidate: bool = False
    manual_review_cost_usd: float = 28.0
    reference_notes: str = ""


@dataclass(frozen=True)
class LedgerEntry:
    record_id: str
    pack_id: str
    case_id: str
    entity_name: str
    reference_code: str
    amount_usd: float
    currency: str
    event_date: str
    status: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PackDefinition:
    pack_id: str
    title: str
    industry: str
    persona: str
    tagline: str
    manual_case_cost_usd: float
    target_stp_rate: float
    hitl_dollar_threshold: float
    hitl_confidence_threshold: float
    allow_auto_denial: bool
    public_data_badge: str
    real_public_share_pct: float
    supports_vision: bool
    supports_sft_flywheel: bool
    criteria_rubric: list[CriterionSpec]
    policy_chunks: list[PolicyChunk]
    cases: list[SampleCase]
    ledger_entries: list[LedgerEntry]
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
    resolved_pack = str(pack_dir.resolve()) + os.sep
    for rel_path, expected_hash in files.items():
        target = (pack_dir / rel_path).resolve()
        if not str(target).startswith(resolved_pack):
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

    chunks_raw = json.loads((pack_dir / "corpus" / "policy_chunks.json").read_text(encoding="utf-8"))
    chunks = [PolicyChunk(**item) for item in chunks_raw]

    cases_raw = json.loads((pack_dir / "corpus" / "cases.json").read_text(encoding="utf-8"))
    cases = [SampleCase(**item) for item in cases_raw]

    ledger_raw = json.loads((pack_dir / "corpus" / "ledger.json").read_text(encoding="utf-8"))
    ledger_entries = [LedgerEntry(**item) for item in ledger_raw]

    rubric = [CriterionSpec(**item) for item in cfg.get("criteria_rubric", [])]

    return PackDefinition(
        pack_id=str(cfg["pack_id"]),
        title=str(cfg["title"]),
        industry=str(cfg["industry"]),
        persona=str(cfg["persona"]),
        tagline=str(cfg["tagline"]),
        manual_case_cost_usd=float(cfg.get("manual_case_cost_usd", 28.0)),
        target_stp_rate=float(cfg.get("target_stp_rate", 0.55)),
        hitl_dollar_threshold=float(cfg.get("hitl_dollar_threshold", 500.0)),
        hitl_confidence_threshold=float(cfg.get("hitl_confidence_threshold", 0.82)),
        allow_auto_denial=bool(cfg.get("allow_auto_denial", False)),
        public_data_badge=str(cfg.get("public_data_badge", "US Gov eCFR Public Domain")),
        real_public_share_pct=float(cfg.get("real_public_share_pct", 80.0)),
        supports_vision=bool(cfg.get("supports_vision", True)),
        supports_sft_flywheel=bool(cfg.get("supports_sft_flywheel", True)),
        criteria_rubric=rubric,
        policy_chunks=chunks,
        cases=cases,
        ledger_entries=ledger_entries,
        manifest=manifest,
        pack_dir=pack_dir,
    )


class PackRegistry:
    """In-memory registry of all verified declarative packet adjudication packs."""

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

    def get_case(self, pack_id: str, case_id: str) -> SampleCase:
        pack = self.get_pack(pack_id)
        for c in pack.cases:
            if c.case_id == case_id:
                return c
        raise KeyError(f"Unknown case_id {case_id!r} in pack {pack_id!r}")

    def resolve_asset_path(self, pack_id: str, filename: str) -> Path:
        pack = self.get_pack(pack_id)
        safe_name = os.path.basename(filename or "")
        if safe_name != filename or not safe_name or "/" in filename or "\\" in filename:
            raise ValueError(f"Invalid asset filename: {filename!r}")
        assets_dir = (pack.pack_dir / "assets").resolve()
        target = (assets_dir / safe_name).resolve()
        if not str(target).startswith(str(assets_dir) + os.sep):
            raise ValueError(f"Asset path escapes assets directory: {filename!r}")
        if not target.is_file():
            raise FileNotFoundError(f"Asset not found: {pack_id}/assets/{safe_name}")
        return target
