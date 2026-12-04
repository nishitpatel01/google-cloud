"""Phase 5 static & dry-run verification for Dockerfile, Terraform IaC, and lifecycle scripts."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SOLUTION_ROOT = Path(__file__).resolve().parents[2]
TF_DIR = SOLUTION_ROOT / "infra" / "terraform"


def test_dockerfile_multistage_nonroot_pinned_and_healthcheck() -> None:
    dockerfile = (SOLUTION_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM node:22-slim AS frontend-builder" in dockerfile
    assert "FROM python:3.12-slim AS runtime" in dockerfile
    assert "requirements.lock" in dockerfile
    assert "USER 10001" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "uvicorn app.main:app" in dockerfile

    lock = (SOLUTION_ROOT / "backend" / "requirements.lock").read_text(encoding="utf-8")
    lines = [l.strip() for l in lock.splitlines() if l.strip() and not l.startswith("#")]
    assert len(lines) >= 20
    assert all("==" in l for l in lines)
    assert not any("pytest==" in l for l in lines)


def test_ignore_files_exclude_secrets_docs_and_venvs() -> None:
    for name in (".dockerignore", ".gcloudignore"):
        text = (SOLUTION_ROOT / name).read_text(encoding="utf-8")
        for required in (".venv/", "deploy/*.env", "frontend/node_modules/", "docs/", "backend/tests/"):
            assert required in text, f"{name} missing required exclusion {required}"


def test_terraform_iac_contains_6_key_labels_workflows_firestore_and_dual_cloudrun() -> None:
    expected_files = (
        "versions.tf",
        "variables.tf",
        "locals.tf",
        "apis.tf",
        "iam.tf",
        "data_and_workflows.tf",
        "cloudrun.tf",
        "outputs.tf",
        "terraform.tfvars.example",
    )
    for fname in expected_files:
        assert (TF_DIR / fname).is_file(), f"Missing Terraform file: {fname}"

    locals_tf = (TF_DIR / "locals.tf").read_text(encoding="utf-8")
    for key in ("portfolio", "solution_id", "solution", "tier", "managed_by", "env"):
        assert key in locals_tf
    assert '"acc04"' in locals_tf
    assert '"ops_war_room"' in locals_tf

    data_tf = (TF_DIR / "data_and_workflows.tf").read_text(encoding="utf-8")
    assert "google_firestore_database" in data_tf
    assert "FIRESTORE_NATIVE" in data_tf
    assert "google_workflows_workflow" in data_tf
    assert "o2c_saga.yaml" in data_tf
    assert "secops_contain.yaml" in data_tf
    assert "sre_rollback.yaml" in data_tf
    assert "labels        = local.common_labels" in data_tf or "labels          = local.common_labels" in data_tf

    run_tf = (TF_DIR / "cloudrun.tf").read_text(encoding="utf-8")
    assert 'resource "google_cloud_run_v2_service" "live"' in run_tf
    assert 'resource "google_cloud_run_v2_service" "replay"' in run_tf
    assert "REQUIRE_IAP_AUTH" in run_tf
    assert "IAP_EXPECTED_AUDIENCE" in run_tf
    assert "GOOGLE_GENAI_USE_VERTEXAI" in run_tf
    assert "local.common_labels" in run_tf


def test_lifecycle_scripts_executable_syntax_and_dry_run() -> None:
    for script in ("deploy.sh", "teardown.sh", "inventory_resources.sh"):
        p = SOLUTION_ROOT / "scripts" / script
        assert p.is_file()
        assert os.access(p, os.X_OK), f"Script must be executable: {p}"
        res = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True)
        assert res.returncode == 0, f"Syntax error in {script}: {res.stderr}"

    example_env = SOLUTION_ROOT / "deploy" / "cloudrun.env.example"
    assert example_env.is_file()

    dry_deploy = subprocess.run(
        [str(SOLUTION_ROOT / "scripts" / "deploy.sh"), "--env-file", str(example_env), "--dry-run"],
        capture_output=True,
        text=True,
    )
    assert dry_deploy.returncode == 0, dry_deploy.stderr
    assert "DRY RUN: validated cleanly" in dry_deploy.stdout
    assert "solution_id=acc04" in dry_deploy.stdout

    dry_teardown = subprocess.run(
        [str(SOLUTION_ROOT / "scripts" / "teardown.sh"), "--env-file", str(example_env), "--dry-run"],
        capture_output=True,
        text=True,
    )
    assert dry_teardown.returncode == 0, dry_teardown.stderr
    assert "DRY RUN: no resources were deleted." in dry_teardown.stdout
