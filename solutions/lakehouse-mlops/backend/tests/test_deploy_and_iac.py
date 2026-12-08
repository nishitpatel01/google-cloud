"""Deployment, container security, Terraform IaC, and walkthrough asset regression tests."""

from __future__ import annotations

from pathlib import Path

SOLUTION_ROOT = Path(__file__).resolve().parents[2]


def test_dockerfile_non_root_multistage_and_pinned_lockfile() -> None:
    dockerfile = (SOLUTION_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "AS frontend-builder" in dockerfile
    assert "AS runtime" in dockerfile
    assert "USER 10001" in dockerfile
    assert "backend/requirements.lock" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "--workers 1" in dockerfile

    lock = (SOLUTION_ROOT / "backend" / "requirements.lock").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in lock.splitlines() if ln.strip() and not ln.startswith("#")]
    assert len(lines) >= 40
    assert all("==" in ln for ln in lines)
    assert "pytest==" not in lock
    assert "google-adk==" in lock


def test_gcloudignore_and_dockerignore_exclude_docs_and_secrets() -> None:
    for fname in (".gcloudignore", ".dockerignore"):
        text = (SOLUTION_ROOT / fname).read_text(encoding="utf-8")
        for required in ("docs/", ".venv/", ".env", "deploy/*.env", "frontend/node_modules/", "*.tfstate*"):
            assert required in text, f"{fname} must exclude {required}"


def test_terraform_iac_enforces_6_key_labels_and_biglake_wiring() -> None:
    tf_dir = SOLUTION_ROOT / "infra" / "terraform"
    expected_files = [
        "versions.tf",
        "variables.tf",
        "locals.tf",
        "apis.tf",
        "iam.tf",
        "data_and_workflows.tf",
        "cloudrun.tf",
        "outputs.tf",
        "terraform.tfvars.example",
    ]
    for name in expected_files:
        assert (tf_dir / name).is_file(), f"Missing Terraform file: {name}"

    locals_tf = (tf_dir / "locals.tf").read_text(encoding="utf-8")
    for key in ("portfolio", "solution_id", "solution", "tier", "managed_by", "env"):
        assert key in locals_tf

    data_tf = (tf_dir / "data_and_workflows.tf").read_text(encoding="utf-8")
    assert "google_storage_bucket" in data_tf
    assert 'public_access_prevention    = "enforced"' in data_tf
    assert "uniform_bucket_level_access = true" in data_tf
    assert "google_bigquery_connection" in data_tf
    assert "google_firestore_database" in data_tf
    assert "google_workflows_workflow" in data_tf

    run_tf = (tf_dir / "cloudrun.tf").read_text(encoding="utf-8")
    for env_key in (
        "BIGLAKE_CONNECTION",
        "GCS_BUCKET",
        "WORKFLOW_CT_RETRAIN",
        "MAX_BYTES_BILLED",
        "REQUIRE_IAP_AUTH",
        "MODEL_ARMOR_TEMPLATE_ID",
    ):
        assert env_key in run_tf


def test_walkthrough_screenshots_present_and_valid_png() -> None:
    img_dir = SOLUTION_ROOT / "docs" / "images"
    expected = [
        "01_analyst_loop.png",
        "02_mlops_shapley_drift_ct.png",
        "03_compare_fanout.png",
        "04_benchmarks_tco.png",
    ]
    for name in expected:
        p = img_dir / name
        assert p.is_file(), f"Missing walkthrough screenshot: {p}"
        data = p.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", f"Invalid PNG header in {p}"
        assert len(data) > 50_000, f"Unexpectedly small screenshot {p} ({len(data)} bytes)"
