#!/usr/bin/env bash
# Safe teardown script for ACC-02 Cloud Run, Workflows, Artifact Registry, and SA resources.
# Preserves BigQuery dataset, GCS BigLake Parquet bucket, BigLake connection, and Firestore DB
# unless --purge-data is explicitly passed.
#
# Usage:
#   ./scripts/teardown.sh --dry-run
#   ./scripts/teardown.sh --yes
#   ./scripts/teardown.sh --yes --purge-data
set -euo pipefail

readonly SOLUTION_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${SOLUTION_ROOT}/deploy/cloudrun.env"
MODE=""
PURGE_DATA="false"
declare -A CFG=()

die() { echo "ERROR: $*" >&2; exit 1; }

while (($#)); do
  case "$1" in
    --env-file) (($# >= 2)) || die "--env-file requires a path"; ENV_FILE="$2"; shift 2 ;;
    --dry-run) MODE="dry-run"; shift ;;
    --yes) MODE="apply"; shift ;;
    --purge-data) PURGE_DATA="true"; shift ;;
    -h|--help)
      echo "Usage: ./scripts/teardown.sh [--env-file PATH] [--purge-data] (--dry-run | --yes)"
      exit 0
      ;;
    *) die "Unknown argument: $1" ;;
  esac
done
[[ -n "$MODE" ]] || die "Pass --dry-run to preview or --yes to tear down."
[[ -f "$ENV_FILE" ]] || die "Config file not found: $ENV_FILE"

while IFS= read -r line || [[ -n "$line" ]]; do
  line="${line%$'\r'}"
  [[ -z "${line//[[:space:]]/}" || "$line" =~ ^[[:space:]]*# ]] && continue
  k="${line%%=*}"; k="${k//[[:space:]]/}"
  v="${line#*=}"; v="${v#\"}"; v="${v%\"}"; v="${v#\'}"; v="${v%\'}"
  CFG["$k"]="$v"
done < "$ENV_FILE"

PROJ="${CFG[GCP_PROJECT_ID]:-}"
REGION="${CFG[GCP_REGION]:-us-central1}"
BQ_LOCATION="${CFG[BQ_LOCATION]:-US}"
SERVICE_NAME="${CFG[SERVICE_NAME]:-acc02-lakehouse-ui}"
REPLAY_SERVICE_NAME="${CFG[REPLAY_SERVICE_NAME]:-acc02-lakehouse-replay}"
ARTIFACT_REPO="${CFG[ARTIFACT_REPO]:-acc02-lakehouse-mlops}"
RUNTIME_SA="${CFG[RUNTIME_SA_NAME]:-acc02-lakehouse-run}@${PROJ}.iam.gserviceaccount.com"
REPLAY_SA="${CFG[REPLAY_SA_NAME]:-acc02-lakehouse-replay}@${PROJ}.iam.gserviceaccount.com"
BQ_DATASET="${CFG[BQ_DATASET]:-acc02_lakehouse_mlops}"
BIGLAKE_CONN="${CFG[BIGLAKE_CONNECTION]:-acc02-biglake-conn}"
FIRESTORE_DB="${CFG[FIRESTORE_DATABASE]:-acc02-lakehouse-mlops}"
WORKFLOW_CT="${CFG[WORKFLOW_CT_RETRAIN]:-acc02-ct-retrain}"
SAFE_PROJ="$(echo "$PROJ" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9-]+/-/g; s/^-+//; s/-+$//')"
GCS_BUCKET="${CFG[GCS_BUCKET]:-${SAFE_PROJ}-acc02-lakehouse-mlops}"

[[ -n "$PROJ" ]] || die "GCP_PROJECT_ID is required in $ENV_FILE"

echo "=== ACC-02 Teardown Plan (project=${PROJ}, region=${REGION}, purge_data=${PURGE_DATA}) ==="
echo "  - Delete Cloud Run services : ${SERVICE_NAME}, ${REPLAY_SERVICE_NAME}"
echo "  - Delete Cloud Workflow     : ${WORKFLOW_CT}"
echo "  - Delete Artifact Repo      : ${ARTIFACT_REPO}"
echo "  - Delete Service Accounts   : ${RUNTIME_SA}, ${REPLAY_SA}"
if [[ "$PURGE_DATA" == "true" ]]; then
  echo "  - PURGE BigQuery dataset    : ${PROJ}.${BQ_DATASET}"
  echo "  - PURGE BigLake connection  : ${PROJ}.${BQ_LOCATION}.${BIGLAKE_CONN}"
  echo "  - PURGE GCS Parquet bucket  : gs://${GCS_BUCKET}"
  echo "  - PURGE Firestore database  : ${FIRESTORE_DB}"
else
  echo "  - PRESERVE Data Stores      : ${PROJ}.${BQ_DATASET}, gs://${GCS_BUCKET}, ${BIGLAKE_CONN}, Firestore ${FIRESTORE_DB}"
fi

if [[ "$MODE" == "dry-run" ]]; then
  echo "DRY RUN: no resources were deleted."
  exit 0
fi

gc() {
  CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }datacloud.cli" \
    gcloud --project="$PROJ" --quiet "$@"
}

gc run services delete "$SERVICE_NAME" --region="$REGION" || true
gc run services delete "$REPLAY_SERVICE_NAME" --region="$REGION" || true
gc workflows delete "$WORKFLOW_CT" --location="$REGION" || true
gc artifacts repositories delete "$ARTIFACT_REPO" --location="$REGION" || true
gc iam service-accounts delete "$RUNTIME_SA" || true
gc iam service-accounts delete "$REPLAY_SA" || true

if [[ "$PURGE_DATA" == "true" ]]; then
  CLOUDSDK_METRICS_ENVIRONMENT="datacloud.cli" bq --project_id="$PROJ" rm -r -f -d "${PROJ}:${BQ_DATASET}" || true
  CLOUDSDK_METRICS_ENVIRONMENT="datacloud.cli" bq --project_id="$PROJ" rm --connection --location="$BQ_LOCATION" "$BIGLAKE_CONN" || true
  gc storage rm -r "gs://${GCS_BUCKET}" || true
  gc firestore databases delete --database="$FIRESTORE_DB" || true
fi

echo "Teardown complete. Run GCP_PROJECT_ID=${PROJ} ./scripts/inventory_resources.sh to audit remaining resources."
