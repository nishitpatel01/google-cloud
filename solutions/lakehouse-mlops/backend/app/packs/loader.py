"""Declarative Pack Loader with SHA-256 MANIFEST verification for ACC-02."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class SampleQuestion:
    question_id: str
    title: str
    question: str
    category: str
    expected_sql_features: list[str]
    expected_chart_type: str
    fanout_trap: bool = False
    manual_minutes_saved: int = 240
    reference_sql: str = ""
    reference_notes: str = ""


@dataclass(frozen=True)
class PackDefinition:
    pack_id: str
    title: str
    industry: str
    persona: str
    tagline: str
    manual_baseline_cost_usd: float
    manual_baseline_hours: float
    public_data_badge: str
    real_public_share_pct: float
    uses_biglake_parquet: bool
    supports_mlops_ct: bool
    primary_tables: list[str]
    questions: list[SampleQuestion]
    metrics_glossary: dict[str, Any] = field(default_factory=dict)
    manifest: dict[str, Any] = field(default_factory=dict)
    pack_dir: Path = Path(".")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class PackRegistry:
    """Loads, validates, and caches all declarative lakehouse packs under packs/."""

    def __init__(self, packs_dir: Path) -> None:
        self._packs_dir = packs_dir
        self._packs: dict[str, PackDefinition] = {}
        self.reload()

    def reload(self) -> None:
        self._packs.clear()
        if not self._packs_dir.exists():
            return
        for child in sorted(self._packs_dir.iterdir()):
            if not child.is_dir():
                continue
            pack_yaml = child / "pack.yaml"
            if not pack_yaml.exists():
                continue
            pack = self._load_pack_dir(child)
            self._packs[pack.pack_id] = pack

    def _load_pack_dir(self, pack_dir: Path) -> PackDefinition:
        raw = yaml.safe_load((pack_dir / "pack.yaml").read_text(encoding="utf-8"))
        metrics_path = pack_dir / "metrics.yaml"
        metrics = (
            yaml.safe_load(metrics_path.read_text(encoding="utf-8"))
            if metrics_path.exists()
            else {}
        )
        manifest_path = pack_dir / "corpus" / "MANIFEST.json"
        manifest = (
            json.loads(manifest_path.read_text(encoding="utf-8"))
            if manifest_path.exists()
            else {}
        )
        questions = [
            SampleQuestion(
                question_id=q["question_id"],
                title=q["title"],
                question=q["question"],
                category=q.get("category", "analytics"),
                expected_sql_features=list(q.get("expected_sql_features", [])),
                expected_chart_type=q.get("expected_chart_type", "bar"),
                fanout_trap=bool(q.get("fanout_trap", False)),
                manual_minutes_saved=int(q.get("manual_minutes_saved", 240)),
                reference_sql=q.get("reference_sql", ""),
                reference_notes=q.get("reference_notes", ""),
            )
            for q in raw.get("questions", [])
        ]
        return PackDefinition(
            pack_id=raw["pack_id"],
            title=raw["title"],
            industry=raw["industry"],
            persona=raw["persona"],
            tagline=raw["tagline"],
            manual_baseline_cost_usd=float(raw["manual_baseline_cost_usd"]),
            manual_baseline_hours=float(raw.get("manual_baseline_hours", 5.0)),
            public_data_badge=raw["public_data_badge"],
            real_public_share_pct=float(raw.get("real_public_share_pct", 100.0)),
            uses_biglake_parquet=bool(raw.get("uses_biglake_parquet", False)),
            supports_mlops_ct=bool(raw.get("supports_mlops_ct", False)),
            primary_tables=list(raw.get("primary_tables", [])),
            questions=questions,
            metrics_glossary=metrics or {},
            manifest=manifest,
            pack_dir=pack_dir,
        )

    def list_packs(self) -> list[PackDefinition]:
        return list(self._packs.values())

    def get_pack(self, pack_id: str) -> PackDefinition:
        if pack_id not in self._packs:
            raise KeyError(f"Unknown pack_id: {pack_id!r}")
        return self._packs[pack_id]

    def get_question(self, pack_id: str, question_id: str) -> SampleQuestion:
        pack = self.get_pack(pack_id)
        for q in pack.questions:
            if q.question_id == question_id:
                return q
        raise KeyError(f"Unknown question_id {question_id!r} in pack {pack_id!r}")

    def verify_manifest_hashes(self, pack_id: str) -> list[str]:
        """Verify SHA-256 digests of every corpus artifact declared in MANIFEST.json."""
        pack = self.get_pack(pack_id)
        manifest_path = pack.pack_dir / "corpus" / "MANIFEST.json"
        if not manifest_path.exists():
            return [f"Missing MANIFEST.json for pack {pack_id}"]
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        errors: list[str] = []
        files = manifest.get("files", {})
        if not files:
            errors.append(f"Empty files map in MANIFEST.json for pack {pack_id}")
        for rel_name, expected_sha in files.items():
            target = pack.pack_dir / "corpus" / rel_name
            if not target.exists():
                errors.append(f"Missing corpus file: {rel_name}")
                continue
            actual = sha256_file(target)
            if actual != expected_sha:
                errors.append(
                    f"SHA-256 mismatch for {rel_name}: expected {expected_sha[:12]}..., got {actual[:12]}..."
                )
        return errors

    def load_corpus_json(self, pack_id: str, filename: str) -> Any:
        pack = self.get_pack(pack_id)
        path = pack.pack_dir / "corpus" / filename
        if not path.exists():
            raise FileNotFoundError(f"Corpus file not found: {path}")
        return json.loads(path.read_text(encoding="utf-8"))
