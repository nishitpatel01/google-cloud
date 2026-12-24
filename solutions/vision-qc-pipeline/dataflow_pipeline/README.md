# Tier-2 Apache Beam / Dataflow Flex Template

This directory is intentionally **decoupled** from the Tier-1 Cloud Run runtime image (excluded via `.dockerignore` and `.gcloudignore`). Tier-1 deployments run serverless at near-zero idle cost; enable this template when scaling to continuous multi-line factory camera feeds (`enable_enterprise_scale = true` in Terraform).

## Capabilities

- **Streaming mode (`--mode=stream`)**: Reads JSON inspection events from Pub/Sub (`str10-vision-qc-events`), validates and enforces the deterministic `allow_critical_auto_pass=false` invariant, writes valid records to BigQuery via Storage Write API, and routes malformed payloads to the dead-letter topic (`str10-vision-qc-dlq`).
- **Batch mode (`--mode=batch`)**: Reads NDJSON batches from Cloud Storage and loads normalized rows into BigQuery using `$0` file loads.

## Build & Launch Example

```bash
export PROJECT_ID="your-gcp-project"
export REGION="us-central1"
export BUCKET="${PROJECT_ID}-str10-vision-qc-pipeline"
export IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/str10-vision-qc-pipeline/vision-beam-flex:latest"

gcloud builds submit \
  --project="${PROJECT_ID}" \
  --config=- . <<EOF
steps:
  - name: gcr.io/cloud-builders/docker
    args: ["build", "-f", "Dockerfile.flex", "-t", "${IMAGE}", "."]
images: ["${IMAGE}"]
EOF

gcloud dataflow flex-template build \
  "gs://${BUCKET}/templates/vision-qc-flex.json" \
  --project="${PROJECT_ID}" \
  --image="${IMAGE}" \
  --sdk-language="PYTHON" \
  --metadata-file="metadata.json"

gcloud dataflow flex-template run "str10-vision-qc-stream-$(date +%Y%m%d-%H%M)" \
  --project="${PROJECT_ID}" \
  --region="${REGION}" \
  --template-file-gcs-location="gs://${BUCKET}/templates/vision-qc-flex.json" \
  --staging-location="gs://${BUCKET}/dataflow/staging" \
  --temp-location="gs://${BUCKET}/dataflow/temp" \
  --parameters="mode=stream,input_subscription=projects/${PROJECT_ID}/subscriptions/str10-vision-qc-events-sub,output_table=${PROJECT_ID}:str10_vision_qc_pipeline.inspections,dlq_topic=projects/${PROJECT_ID}/topics/str10-vision-qc-dlq"
```
