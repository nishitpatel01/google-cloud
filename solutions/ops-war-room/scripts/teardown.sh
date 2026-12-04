#!/usr/bin/env bash
# Safe teardown script for ACC-04 Cloud Run, Workflows, Artifact Registry, and SA resources.
# Preserves BigQuery dataset & named Firestore Native DB unless --purge-data is explicitly passed.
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
SERVICE_NAME="${CFG[SERVICE_NAME]:-acc04-warroom-ui}"
REPLAY_SERVICE_NAME="${CFG[REPLAY_SERVICE_NAME]:-acc04-warroom-replay}"
ARTIFACT_REPO="${CFG[ARTIFACT_REPO]:-acc04-ops-war-room}"
RUNTIME_SA="${CFG[RUNTIME_SA_NAME]:-acc04-warroom-run}@${PROJ}.iam.gserviceaccount.com"
REPLAY_SA="${CFG[REPLAY_SA_NAME]:-acc04-warroom-replay}@${PROJ}.iam.gserviceaccount.com"
BQ_DATASET="${CFG[BQ_DATASET]:-acc04_ops_war_room}"
FIRESTORE_DB="${CFG[FIRESTORE_DATABASE]:-acc04-ops-war-room}"
WORKFLOW_O2C="${CFG[WORKFLOW_O2C]:-acc04-o2c-saga}"
WORKFLOW_SECOPS="${CFG[WORKFLOW_SECOPS]:-acc04-secops-contain}"
WORKFLOW_SRE="${CFG[WORKFLOW_SRE]:-acc04-sre-rollback}"

[[ -n "$PROJ" ]] || die "GCP_PROJECT_ID is required in $ENV_FILE"

echo "=== ACC-04 Teardown Plan (project=${PROJ}, region=${REGION}, purge_data=${PURGE_DATA}) ==="
echo "  - Delete Cloud Run services : ${SERVICE_NAME}, ${REPLAY_SERVICE_NAME}"
echo "  - Delete Cloud Workflows    : ${WORKFLOW_O2C}, ${WORKFLOW_SECOPS}, ${WORKFLOW_SRE}"
echo "  - Delete Artifact Repo      : ${ARTIFACT_REPO}"
echo "  - Delete Service Accounts   : ${RUNTIME_SA}, ${REPLAY_SA}"
if [[ "$PURGE_DATA" == "true" ]]; then
  echo "  - PURGE BigQuery dataset    : ${PROJ}.${BQ_DATASET}"
  echo "  - PURGE Firestore database  : ${FIRESTORE_DB}"
else
  echo "  - PRESERVE Data Stores      : ${PROJ}.${BQ_DATASET}, Firestore ${FIRESTORE_DB} (pass --purge-data to delete)"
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
gc workflows delete "$WORKFLOW_O2C" --location="$REGION" || true
gc workflows delete "$WORKFLOW_SECOPS" --location="$REGION" || true
gc workflows delete "$WORKFLOW_SRE" --location="$REGION" || true
gc artifacts repositories delete "$ARTIFACT_REPO" --location="$REGION" || true
gc iam service-accounts delete "$RUNTIME_SA" || true
gc iam service-accounts delete "$REPLAY_SA" || true

if [[ "$PURGE_DATA" == "true" ]]; then
  CLOUDSDK_METRICS_ENVIRONMENT="datacloud.cli" bq --project_id="$PROJ" rm -r -f -d "${PROJ}:${BQ_DATASET}" || true
  gc firestore databases delete --database="$FIRESTORE_DB" || true
fi

echo "Teardown complete. Run GCP_PROJECT_ID=${PROJ} ./scripts/inventory_resources.sh to audit remaining resources."
