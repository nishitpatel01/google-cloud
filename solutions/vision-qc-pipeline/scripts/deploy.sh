#!/usr/bin/env bash
# Turnkey 1-command Tier-1 Serverless Cloud Run deployer for STR-10
# (Automated Visual Defect QC & Retail Shelf Analytics Pipeline).
#
# Supports direct Cloud Run (ACCESS_MODE=iap|public, INGRESS_MODE=all) AND Org Policy v2
# environments fronted by a Global External ALB + Backend-Service IAP
# (INGRESS_MODE=internal-and-cloud-load-balancing, optional IAP_BACKEND_SERVICE_AUDIENCE).
#
# Usage:
#   cp deploy/cloudrun.env.example deploy/cloudrun.env   # git-ignored
#   ./scripts/deploy.sh --dry-run                        # validate config & print plan (no gcloud calls)
#   ./scripts/deploy.sh --yes                            # provision, build remotely, deploy & verify
#   ./scripts/deploy.sh --yes --skip-seed                # skip BigQuery/GCS/Firestore/PubSub reseeding
set -euo pipefail

readonly SOLUTION_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${SOLUTION_ROOT}/deploy/cloudrun.env"
MODE=""
SKIP_SEED="false"
SKIP_BUILD="false"
declare -A CFG=()
TMP_FILES=()

readonly PORTFOLIO_ID="gcp_ai_accelerators"
readonly SOLUTION_ID="str10"
readonly SOLUTION_SLUG="vision_qc_pipeline"

readonly TIER1_APIS=(
  "run.googleapis.com"
  "aiplatform.googleapis.com"
  "vision.googleapis.com"
  "pubsub.googleapis.com"
  "bigquery.googleapis.com"
  "storage.googleapis.com"
  "firestore.googleapis.com"
  "dlp.googleapis.com"
  "modelarmor.googleapis.com"
  "artifactregistry.googleapis.com"
  "cloudbuild.googleapis.com"
  "cloudasset.googleapis.com"
  "iap.googleapis.com"
)

readonly RUNTIME_ROLES=(
  "roles/aiplatform.user"
  "roles/serviceusage.serviceUsageConsumer"
  "roles/pubsub.publisher"
  "roles/bigquery.jobUser"
  "roles/datastore.user"
  "roles/dlp.user"
  "roles/modelarmor.user"
  "roles/logging.logWriter"
  "roles/cloudtrace.agent"
)

die() { echo "ERROR: $*" >&2; exit 1; }
plan() { echo "PLAN  $*"; }

usage() {
  cat <<'EOF'
Usage: ./scripts/deploy.sh [--env-file PATH] [--skip-seed] [--skip-build] (--dry-run | --yes)
  --env-file PATH   Deployment env file (default: deploy/cloudrun.env)
  --skip-seed       Skip BigQuery / GCS / Firestore seeding on fast UI redeployments
  --skip-build      Skip Cloud Build image build (reuse existing tagged image in Artifact Registry)
  --dry-run         Validate config and print resource/label plan without calling gcloud
  --yes             Execute idempotent deployment on Google Cloud
EOF
}

parse_args() {
  while (($#)); do
    case "$1" in
      --env-file) (($# >= 2)) || die "--env-file requires a path"; ENV_FILE="$2"; shift 2 ;;
      --skip-seed) SKIP_SEED="true"; shift ;;
      --skip-build) SKIP_BUILD="true"; shift ;;
      --dry-run) MODE="dry-run"; shift ;;
      --yes) MODE="apply"; shift ;;
      -h|--help) usage; exit 0 ;;
      *) usage >&2; die "Unknown argument: $1" ;;
    esac
  done
  [[ -n "$MODE" ]] || { usage >&2; die "Pass --dry-run to preview or --yes to apply."; }
}

load_env() {
  [[ -f "$ENV_FILE" ]] || die "Config file not found: $ENV_FILE (copy deploy/cloudrun.env.example)"
  local line key val
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ -z "${line//[[:space:]]/}" || "$line" =~ ^[[:space:]]*# ]] && continue
    [[ "$line" == *=* ]] || die "Invalid KEY=VALUE line in $ENV_FILE: $line"
    key="${line%%=*}"; key="${key//[[:space:]]/}"
    val="${line#*=}"; val="${val#\"}"; val="${val%\"}"; val="${val#\'}"; val="${val%\'}"
    CFG["$key"]="$val"
  done < "$ENV_FILE"
}

cfg() { echo "${CFG[$1]:-${2:-}}"; }

apply_defaults() {
  local pair k
  for pair in \
    GCP_REGION=us-central1 APP_ENV=demo IMAGE_TAG=v0.6.0 \
    BQ_DATASET=str10_vision_qc_pipeline BQML_SPC_MODEL=defect_rate_spc_model BQ_LOCATION=US \
    FIRESTORE_DATABASE=str10-vision-qc-pipeline \
    PUBSUB_TOPIC=str10-vision-qc-events \
    ARTIFACT_REPO=str10-vision-qc-pipeline \
    SERVICE_NAME=str10-vision-ui REPLAY_SERVICE_NAME=str10-vision-replay \
    RUNTIME_SA_NAME=str10-vision-run REPLAY_SA_NAME=str10-vision-replay \
    MODEL_ARMOR_LOCATION=us-central1 MODEL_ARMOR_TEMPLATE_ID=str10-vision-qc-pipeline-guardrail \
    ENABLE_DATAFLOW_TIER2=false \
    MAX_BYTES_BILLED=104857600 ACCESS_MODE=iap INGRESS_MODE=all DEPLOY_REPLAY=true \
    MIN_INSTANCES=0 MAX_INSTANCES=2 CPU=1 MEMORY=2Gi TIMEOUT=600 CONCURRENCY=20; do
    k="${pair%%=*}"
    [[ -n "${CFG[$k]:-}" ]] || CFG["$k"]="${pair#*=}"
  done
  if [[ -z "${CFG[GCS_BUCKET]:-}" && -n "${CFG[GCP_PROJECT_ID]:-}" ]]; then
    local safe_proj
    safe_proj="$(echo "${CFG[GCP_PROJECT_ID]}" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9-]+/-/g; s/^-+//; s/-+$//')"
    CFG["GCS_BUCKET"]="${safe_proj}-str10-vision-qc-pipeline"
  fi
}

check_re() { [[ "$(cfg "$1")" =~ $2 ]] || die "$1 is invalid ('$(cfg "$1")'): $3"; }

validate_config() {
  [[ -n "$(cfg GCP_PROJECT_ID)" ]] || die "GCP_PROJECT_ID is required"
  check_re GCP_PROJECT_ID '^[a-z][a-z0-9-]{4,28}[a-z0-9]$' "6-30 lowercase letters, digits, hyphens"
  check_re GCP_REGION '^[a-z]+-[a-z]+[0-9]+$' "valid GCP region (e.g. us-central1)"
  check_re APP_ENV '^[a-z][a-z0-9_-]{1,31}$' "lowercase label-safe env name"
  check_re BQ_DATASET '^[a-z0-9_]{2,40}$' "lowercase dataset name matching ^[a-z0-9_]{2,40}$"
  check_re FIRESTORE_DATABASE '^[a-z][a-z0-9-]{3,62}$' "valid named Firestore database ID"
  check_re PUBSUB_TOPIC '^[a-zA-Z][a-zA-Z0-9._~+%-]{2,254}$' "valid Pub/Sub topic ID"
  check_re ARTIFACT_REPO '^[a-z][a-z0-9-]{2,60}$' "lowercase Artifact Registry repository ID"
  check_re SERVICE_NAME '^[a-z][a-z0-9-]{2,48}$' "lowercase Cloud Run service name"
  check_re REPLAY_SERVICE_NAME '^[a-z][a-z0-9-]{2,48}$' "lowercase Cloud Run replay service name"
  check_re RUNTIME_SA_NAME '^[a-z][a-z0-9-]{4,28}[a-z0-9]$' "6-30 char service account ID"
  check_re REPLAY_SA_NAME '^[a-z][a-z0-9-]{4,28}[a-z0-9]$' "6-30 char service account ID"
  [[ "$(cfg ACCESS_MODE)" == "iap" || "$(cfg ACCESS_MODE)" == "public" ]] \
    || die "ACCESS_MODE must be 'iap' or 'public'"
  [[ "$(cfg INGRESS_MODE)" == "all" || "$(cfg INGRESS_MODE)" == "internal-and-cloud-load-balancing" ]] \
    || die "INGRESS_MODE must be 'all' or 'internal-and-cloud-load-balancing'"
  if [[ "$(cfg ACCESS_MODE)" == "iap" && "$(cfg INGRESS_MODE)" == "all" && -z "$(cfg IAP_MEMBERS)" ]]; then
    die "IAP_MEMBERS is required when ACCESS_MODE=iap and INGRESS_MODE=all (e.g., user:you@example.com)"
  fi
}

gc() {
  CLOUDSDK_METRICS_ENVIRONMENT="${CLOUDSDK_METRICS_ENVIRONMENT:+$CLOUDSDK_METRICS_ENVIRONMENT }datacloud.cli" \
    gcloud --project="$(cfg GCP_PROJECT_ID)" --quiet "$@"
}

labels_csv() {
  echo "portfolio=${PORTFOLIO_ID},solution_id=${SOLUTION_ID},solution=${SOLUTION_SLUG},tier=tier1_serverless,managed_by=deploy_script,env=$(cfg APP_ENV)"
}

retry_iam() {
  local attempt
  for attempt in 1 2 3 4 5; do
    if "$@" >/dev/null 2>&1; then return 0; fi
    sleep $((attempt * 2))
  done
  "$@"
}

print_plan() {
  local proj region image labels
  proj="$(cfg GCP_PROJECT_ID)"
  region="$(cfg GCP_REGION)"
  image="${region}-docker.pkg.dev/${proj}/$(cfg ARTIFACT_REPO)/vision-qc-pipeline:$(cfg IMAGE_TAG)"
  labels="$(labels_csv)"
  echo "=== STR-10 Automated Visual Defect QC & Retail Shelf Analytics Pipeline · Cloud Run Deployment Plan ==="
  plan "Project / Region : ${proj} / ${region} (env=$(cfg APP_ENV))"
  plan "6-Key GCP Labels : ${labels}"
  plan "Artifact Repo    : $(cfg ARTIFACT_REPO) (DOCKER, ${region})"
  plan "Container Image  : ${image}"
  plan "Runtime SA       : $(cfg RUNTIME_SA_NAME)@${proj}.iam.gserviceaccount.com"
  plan "GCS Asset Bucket : gs://$(cfg GCS_BUCKET) ($(cfg BQ_LOCATION), uniform access)"
  plan "BigQuery Dataset : ${proj}.$(cfg BQ_DATASET) ($(cfg BQ_LOCATION), BQML=$(cfg BQML_SPC_MODEL), skip_seed=${SKIP_SEED})"
  plan "Firestore Native : $(cfg FIRESTORE_DATABASE) (${region})"
  plan "Pub/Sub Topic    : $(cfg PUBSUB_TOPIC) (REST v1 publisher)"
  plan "Vision / PS Auth : OAuth2 ADC + X-Goog-User-Project (zero browser keys)"
  plan "Dataflow Tier-2  : $(cfg ENABLE_DATAFLOW_TIER2)"
  plan "Model Armor      : $(cfg MODEL_ARMOR_TEMPLATE_ID) ($(cfg MODEL_ARMOR_LOCATION))"
  plan "Live Service     : $(cfg SERVICE_NAME) (ACCESS_MODE=$(cfg ACCESS_MODE), INGRESS=$(cfg INGRESS_MODE), min=$(cfg MIN_INSTANCES), max=$(cfg MAX_INSTANCES), timeout=$(cfg TIMEOUT)s)"
  if [[ "$(cfg DEPLOY_REPLAY)" == "true" ]]; then
    plan "Replay Service   : $(cfg REPLAY_SERVICE_NAME) (zero-credential, role-less SA $(cfg REPLAY_SA_NAME))"
  fi
}

ensure_sa() {
  local sa_id="$1" display="$2"
  local email="${sa_id}@$(cfg GCP_PROJECT_ID).iam.gserviceaccount.com"
  if ! gc iam service-accounts describe "$email" >/dev/null 2>&1; then
    echo "==> Creating service account ${email}"
    gc iam service-accounts create "$sa_id" --display-name="$display" >/dev/null
  fi
}

write_env_yaml() {
  local out="$1"
  shift
  : > "$out"; chmod 600 "$out"
  local kv k v
  for kv in "$@"; do
    k="${kv%%=*}"; v="${kv#*=}"
    printf '%s: "%s"\n' "$k" "${v//\\/\\\\}" >> "$out"
  done
}

apply_deploy() {
  trap 'rm -f "${TMP_FILES[@]:-}"' EXIT
  local proj region labels image live_sa replay_sa project_number bucket ingress_mode
  proj="$(cfg GCP_PROJECT_ID)"
  region="$(cfg GCP_REGION)"
  labels="$(labels_csv)"
  bucket="$(cfg GCS_BUCKET)"
  ingress_mode="$(cfg INGRESS_MODE)"
  image="${region}-docker.pkg.dev/${proj}/$(cfg ARTIFACT_REPO)/vision-qc-pipeline:$(cfg IMAGE_TAG)"
  live_sa="$(cfg RUNTIME_SA_NAME)@${proj}.iam.gserviceaccount.com"
  replay_sa="$(cfg REPLAY_SA_NAME)@${proj}.iam.gserviceaccount.com"

  project_number="$(CLOUDSDK_BILLING_QUOTA_PROJECT="$proj" gc projects describe "$proj" --format='value(projectNumber)')"

  echo "==> [1/8] Enabling required Tier-1 Google Cloud & Vision APIs"
  gc services enable "${TIER1_APIS[@]}" >/dev/null
  if [[ "$(cfg ENABLE_DATAFLOW_TIER2)" == "true" ]]; then
    echo "==> Enabling optional Tier-2 API: dataflow.googleapis.com"
    gc services enable dataflow.googleapis.com >/dev/null
  fi

  echo "==> [2/8] Ensuring labeled Artifact Registry repository $(cfg ARTIFACT_REPO)"
  if ! gc artifacts repositories describe "$(cfg ARTIFACT_REPO)" --location="$region" >/dev/null 2>&1; then
    gc artifacts repositories create "$(cfg ARTIFACT_REPO)" \
      --repository-format=docker \
      --location="$region" \
      --description="STR-10 Vision QC Pipeline images" \
      --labels="$labels" >/dev/null
  else
    gc artifacts repositories update "$(cfg ARTIFACT_REPO)" \
      --location="$region" --update-labels="$labels" >/dev/null
  fi

  if [[ "$SKIP_BUILD" != "true" ]]; then
    echo "==> [3/8] Building multi-stage container remotely via Cloud Build"
    (cd "$SOLUTION_ROOT" && gc builds submit --tag "$image" .)
  else
    echo "==> [3/8] Skipping Cloud Build (--skip-build); reusing ${image}"
  fi

  echo "==> [4/8] Ensuring dedicated least-privilege Runtime SA & IAM bindings"
  ensure_sa "$(cfg RUNTIME_SA_NAME)" "STR-10 Vision QC Pipeline Runtime"
  local role
  for role in "${RUNTIME_ROLES[@]}"; do
    retry_iam gc projects add-iam-policy-binding "$proj" \
      --member="serviceAccount:${live_sa}" --role="$role" --condition=None
  done

  echo "==> [5/8] Ensuring dedicated named Firestore Native DB ($(cfg FIRESTORE_DATABASE)) & Pub/Sub topic"
  if ! gc firestore databases describe --database="$(cfg FIRESTORE_DATABASE)" >/dev/null 2>&1; then
    gc firestore databases create \
      --database="$(cfg FIRESTORE_DATABASE)" \
      --location="$region" \
      --type=firestore-native >/dev/null
  fi
  if ! gc pubsub topics describe "$(cfg PUBSUB_TOPIC)" >/dev/null 2>&1; then
    gc pubsub topics create "$(cfg PUBSUB_TOPIC)" --labels="$labels" >/dev/null
  fi

  echo "==> [6/8] Provisioning Model Armor template, seeding GCS/BQ/Firestore & scoped IAM"
  local pybin="python3"
  [[ -x "${SOLUTION_ROOT}/.venv/bin/python" ]] && pybin="${SOLUTION_ROOT}/.venv/bin/python"
  (
    cd "$SOLUTION_ROOT"
    export GCP_PROJECT_ID="$proj" GCP_REGION="$region" GCP_ENV="$(cfg APP_ENV)" \
           BQ_DATASET="$(cfg BQ_DATASET)" BQML_SPC_MODEL="$(cfg BQML_SPC_MODEL)" \
           BQ_LOCATION="$(cfg BQ_LOCATION)" \
           FIRESTORE_DATABASE="$(cfg FIRESTORE_DATABASE)" \
           PUBSUB_TOPIC="$(cfg PUBSUB_TOPIC)" GCS_BUCKET="$bucket" \
           MODEL_ARMOR_LOCATION="$(cfg MODEL_ARMOR_LOCATION)" \
           MODEL_ARMOR_TEMPLATE_ID="$(cfg MODEL_ARMOR_TEMPLATE_ID)" DEMO_MODE=live
    PYTHONPATH=backend "$pybin" scripts/provision_model_armor.py \
      --project "$proj" \
      --location "$(cfg MODEL_ARMOR_LOCATION)" \
      --template-id "$(cfg MODEL_ARMOR_TEMPLATE_ID)" \
      --env "$(cfg APP_ENV)"
    if [[ "$SKIP_SEED" != "true" ]]; then
      PYTHONPATH=backend "$pybin" scripts/seed_data.py
    fi
  )

  # Bucket-scoped GCS objectAdmin + Dataset-scoped BigQuery WRITER for runtime SA
  retry_iam gc storage buckets add-iam-policy-binding "gs://${bucket}" \
    --member="serviceAccount:${live_sa}" --role="roles/storage.objectAdmin" || true

  "$pybin" -c '
import sys
from google.cloud import bigquery
proj, ds, sa = sys.argv[1], sys.argv[2], sys.argv[3]
c = bigquery.Client(project=proj)
dataset = c.get_dataset(f"{proj}.{ds}")
entries = list(dataset.access_entries)
entry = bigquery.AccessEntry(role="WRITER", entity_type="userByEmail", entity_id=sa)
if entry not in entries:
    entries.append(entry)
    dataset.access_entries = entries
    c.update_dataset(dataset, ["access_entries"])
    print(f"[iam] Granted dataset WRITER on {proj}.{ds} to {sa}")
else:
    print(f"[iam] Dataset WRITER already granted on {proj}.{ds} to {sa}")
' "$proj" "$(cfg BQ_DATASET)" "$live_sa"

  echo "==> [7/8] Deploying Live Cloud Run service $(cfg SERVICE_NAME) (ACCESS_MODE=$(cfg ACCESS_MODE), INGRESS=${ingress_mode})"
  local live_envf access_flags iap_aud="" req_iap="false"
  live_envf="$(mktemp)"; TMP_FILES+=("$live_envf")
  if [[ "$ingress_mode" == "internal-and-cloud-load-balancing" ]]; then
    access_flags=(--ingress=internal-and-cloud-load-balancing --no-allow-unauthenticated --no-iap)
    if [[ -n "$(cfg IAP_BACKEND_SERVICE_AUDIENCE)" ]]; then
      req_iap="true"
      iap_aud="$(cfg IAP_BACKEND_SERVICE_AUDIENCE)"
    fi
  elif [[ "$(cfg ACCESS_MODE)" == "iap" ]]; then
    access_flags=(--ingress=all --no-allow-unauthenticated --iap)
    req_iap="true"
    iap_aud="/projects/${project_number}/locations/${region}/services/$(cfg SERVICE_NAME)"
  else
    access_flags=(--ingress=all --allow-unauthenticated --no-iap)
  fi

  write_env_yaml "$live_envf" \
    "GCP_PROJECT_ID=${proj}" \
    "GCP_REGION=${region}" \
    "GOOGLE_GENAI_USE_VERTEXAI=TRUE" \
    "GOOGLE_CLOUD_PROJECT=${proj}" \
    "GOOGLE_CLOUD_LOCATION=global" \
    "GCP_ENV=$(cfg APP_ENV)" \
    "GCP_TIER=tier1_serverless" \
    "BQ_DATASET=$(cfg BQ_DATASET)" \
    "BQML_SPC_MODEL=$(cfg BQML_SPC_MODEL)" \
    "BQ_LOCATION=$(cfg BQ_LOCATION)" \
    "GCS_BUCKET=${bucket}" \
    "FIRESTORE_DATABASE=$(cfg FIRESTORE_DATABASE)" \
    "PUBSUB_TOPIC=$(cfg PUBSUB_TOPIC)" \
    "MAX_BYTES_BILLED=$(cfg MAX_BYTES_BILLED)" \
    "DEMO_MODE=live" \
    "ENABLE_DATAFLOW_TIER2=$(cfg ENABLE_DATAFLOW_TIER2)" \
    "QMS_WEBHOOK_URL=$(cfg QMS_WEBHOOK_URL)" \
    "MODEL_ARMOR_LOCATION=$(cfg MODEL_ARMOR_LOCATION)" \
    "MODEL_ARMOR_TEMPLATE_ID=$(cfg MODEL_ARMOR_TEMPLATE_ID)" \
    "REQUIRE_IAP_AUTH=${req_iap}" \
    "IAP_EXPECTED_AUDIENCE=${iap_aud}"

  gc beta run deploy "$(cfg SERVICE_NAME)" \
    --image="$image" \
    --region="$region" \
    --service-account="$live_sa" \
    "${access_flags[@]}" \
    --env-vars-file="$live_envf" \
    --labels="$labels" \
    --port=8080 \
    --cpu="$(cfg CPU)" \
    --memory="$(cfg MEMORY)" \
    --concurrency="$(cfg CONCURRENCY)" \
    --min-instances="$(cfg MIN_INSTANCES)" \
    --max-instances="$(cfg MAX_INSTANCES)" \
    --timeout="$(cfg TIMEOUT)" >/dev/null

  gc beta services identity create --service=iap.googleapis.com >/dev/null 2>&1 || true
  local iap_agent="serviceAccount:service-${project_number}@gcp-sa-iap.iam.gserviceaccount.com"

  if [[ "$ingress_mode" == "internal-and-cloud-load-balancing" ]]; then
    retry_iam gc run services add-iam-policy-binding "$(cfg SERVICE_NAME)" \
      --region="$region" --member="$iap_agent" --role="roles/run.invoker"
  elif [[ "$(cfg ACCESS_MODE)" == "iap" ]]; then
    echo "==> Configuring direct Cloud Run IAP allowlist for $(cfg SERVICE_NAME)"
    retry_iam gc run services add-iam-policy-binding "$(cfg SERVICE_NAME)" \
      --region="$region" --member="$iap_agent" --role="roles/run.invoker"
    local member
    IFS=',' read -r -a _members <<< "$(cfg IAP_MEMBERS)"
    for member in "${_members[@]}"; do
      retry_iam gc beta iap web add-iam-policy-binding \
        --resource-type=cloud-run --service="$(cfg SERVICE_NAME)" \
        --region="$region" --member="$member" --role="roles/iap.httpsResourceAccessor"
    done
  fi

  if [[ "$(cfg DEPLOY_REPLAY)" == "true" ]]; then
    echo "==> [8/8] Deploying zero-credential Replay service $(cfg REPLAY_SERVICE_NAME)"
    ensure_sa "$(cfg REPLAY_SA_NAME)" "STR-10 Vision QC Pipeline Replay (Role-less)"
    local replay_envf replay_req_iap="false" replay_iap_aud=""
    replay_envf="$(mktemp)"; TMP_FILES+=("$replay_envf")
    if [[ "$ingress_mode" == "internal-and-cloud-load-balancing" && -n "$(cfg REPLAY_IAP_BACKEND_SERVICE_AUDIENCE)" ]]; then
      replay_req_iap="true"
      replay_iap_aud="$(cfg REPLAY_IAP_BACKEND_SERVICE_AUDIENCE)"
    fi
    write_env_yaml "$replay_envf" \
      "GCP_ENV=$(cfg APP_ENV)" \
      "DEMO_MODE=replay" \
      "REQUIRE_IAP_AUTH=${replay_req_iap}" \
      "IAP_EXPECTED_AUDIENCE=${replay_iap_aud}"

    if [[ "$ingress_mode" == "internal-and-cloud-load-balancing" ]]; then
      gc beta run deploy "$(cfg REPLAY_SERVICE_NAME)" \
        --image="$image" \
        --region="$region" \
        --service-account="$replay_sa" \
        --ingress=internal-and-cloud-load-balancing \
        --no-allow-unauthenticated \
        --no-iap \
        --env-vars-file="$replay_envf" \
        --labels="$labels" \
        --port=8080 \
        --cpu=1 \
        --memory=1Gi \
        --concurrency=40 \
        --min-instances=0 \
        --max-instances=3 \
        --timeout=600 >/dev/null
      retry_iam gc run services add-iam-policy-binding "$(cfg REPLAY_SERVICE_NAME)" \
        --region="$region" --member="$iap_agent" --role="roles/run.invoker"
    elif [[ "$(cfg ACCESS_MODE)" == "iap" ]]; then
      gc beta run deploy "$(cfg REPLAY_SERVICE_NAME)" \
        --image="$image" \
        --region="$region" \
        --service-account="$replay_sa" \
        --ingress=all \
        --no-allow-unauthenticated \
        --env-vars-file="$replay_envf" \
        --labels="$labels" \
        --port=8080 \
        --cpu=1 \
        --memory=1Gi \
        --concurrency=40 \
        --min-instances=0 \
        --max-instances=3 \
        --timeout=600 >/dev/null
      if ! gc run services add-iam-policy-binding "$(cfg REPLAY_SERVICE_NAME)" \
        --region="$region" --member="allUsers" --role="roles/run.invoker" >/dev/null 2>&1; then
        echo "NOTE: Org policy blocked allUsers on $(cfg REPLAY_SERVICE_NAME); enabling Cloud IAP for IAP_MEMBERS instead."
        gc beta run services update "$(cfg REPLAY_SERVICE_NAME)" --region="$region" --iap >/dev/null
        retry_iam gc run services add-iam-policy-binding "$(cfg REPLAY_SERVICE_NAME)" \
          --region="$region" --member="$iap_agent" --role="roles/run.invoker"
        local member
        IFS=',' read -r -a _members <<< "$(cfg IAP_MEMBERS)"
        for member in "${_members[@]}"; do
          retry_iam gc beta iap web add-iam-policy-binding \
            --resource-type=cloud-run --service="$(cfg REPLAY_SERVICE_NAME)" \
            --region="$region" --member="$member" --role="roles/iap.httpsResourceAccessor"
        done
      fi
    else
      gc run deploy "$(cfg REPLAY_SERVICE_NAME)" \
        --image="$image" \
        --region="$region" \
        --service-account="$replay_sa" \
        --ingress=all \
        --allow-unauthenticated \
        --env-vars-file="$replay_envf" \
        --labels="$labels" \
        --port=8080 \
        --cpu=1 \
        --memory=1Gi \
        --concurrency=40 \
        --min-instances=0 \
        --max-instances=3 \
        --timeout=600 >/dev/null
    fi
  fi

  local live_url replay_url
  live_url="$(gc run services describe "$(cfg SERVICE_NAME)" --region="$region" --format='value(status.url)')"
  echo ""
  echo "=== Deployment Complete ==="
  echo "  Live Service   : $(cfg SERVICE_NAME) -> ${live_url}"
  if [[ "$(cfg DEPLOY_REPLAY)" == "true" ]]; then
    replay_url="$(gc run services describe "$(cfg REPLAY_SERVICE_NAME)" --region="$region" --format='value(status.url)')"
    echo "  Replay Service : $(cfg REPLAY_SERVICE_NAME) -> ${replay_url}"
  fi
  if [[ "$ingress_mode" == "internal-and-cloud-load-balancing" ]]; then
    echo "  NOTE: INGRESS_MODE=internal-and-cloud-load-balancing requires a Serverless NEG + Global External ALB Backend Service (with Backend-Service IAP) routing HTTPS traffic to each service."
  fi
}

main() {
  parse_args "$@"
  load_env
  apply_defaults
  validate_config
  print_plan
  if [[ "$MODE" == "dry-run" ]]; then
    echo "DRY RUN: validation passed; no Google Cloud changes were made."
    exit 0
  fi
  apply_deploy
}

main "$@"
