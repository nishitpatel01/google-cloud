# Automated Visual Defect QC & Retail Shelf Analytics Pipeline on Google Cloud

**Automated visual defect localization, retail planogram auditing, and deterministic FAA/OSHA/FTC/FDA/FHWA compliance gating on Google Cloud using Vertex AI Gemini 4 (`global`), Cloud Vision API v1, Google ADK `2.17`, BigQuery Hybrid Search (`gemini-embedding-2`) + BQML `ARIMA_PLUS` SPC anomaly detection, Pub/Sub, Firestore, Cloud DLP, Model Armor, and an optional Tier-2 Apache Beam / Dataflow Flex Template.**

![Status: In Progress (v0.5.0)](https://img.shields.io/badge/status-In%20Progress%20(v0.5.0)-FBBC04.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%204%20%C2%B7%20Cloud%20Vision%20%C2%B7%20ADK%20%C2%B7%20BigQuery%20ML%20%C2%B7%20Dataflow-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%243%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## The Problem This Solves

Manual visual quality inspection on factory SMT lines, retail grocery aisles, and civil infrastructure sites misses **15–30%** of defects under shift fatigue and fails to feed structured defect counts, bounding boxes, and root causes into statistical process control (SPC) analytics.

| Industry Vertical | Operational Bottleneck | How the Vision QC Pipeline Solves It |
| :--- | :--- | :--- |
| **Electronics & PCB SMT QC** | Solder bridges and missing SMD resistors after stencil changeovers escape manual inspection until costly downstream failure (`FAA 14 CFR 21.137`, `OSHA 29 CFR 1910.303`). | Pairs **Cloud Vision API v1** OCR with **Gemini 4 Hydrogen** vision localization and enforces `allow_critical_auto_pass=false` in pure Python outside the LLM. |
| **Retail Grocery & CPG Planogram** | Out-of-stock facings, stale expired promo tags, and breached food cartons erode store revenue and violate `FTC 16 CFR 233.1` and `FDA 21 CFR 117.80`. | Computes exact facing compliance %, catches price-tag mismatches and damaged seals, and routes critical holds to two-click SHA-256 CAPA/restock sign-off. |
| **Construction & Structural QC** | Drone captures mix critical concrete spalling / exposed rebar (`FHWA 23 CFR 650.313`, `OSHA 29 CFR 1926.701`) with dark, motion-blurred unusable frames. | Rejects dark or blurred frames deterministically in `~20 ms` **before** calling Cloud Vision or Gemini (`$0.00000` API cost) and tracks critical findings with BQML SPC. |

---

## Target Business & Technical Impact

- **Scrap, Out-of-Stock & Rework ROI**: Catching a drifting defect batch 2 hours earlier avoids **`$5,000–$25,000`** in scrap or recalls, while fixing retail out-of-stocks recovers **`1–3%`** of lost store revenue—against **`~$0.008–$0.015/image`** in Tier-1 serverless GCP spend (`$0–$3/mo` idle).
- **Pre-LLM Deterministic Image Quality Gate**: Measures brightness, contrast, clipping, and Laplacian-variance sharpness using PyMuPDF + pure Python (zero Pillow, zero OpenCV), rejecting unreadable frames at **`$0.00000`** Vision and LLM cost.
- **Strictly Gemini 4 + Claude Opus 5.5**: Supports `gemini-4-hydrogen` (default), `gemini-4-neon`, `gemini-4-argon`, and `gemini-4-carbon` (`location="global"`), Anthropic Claude Opus 5.5, and Vertex AI GenAI Evaluation (`locations/global:evaluateInstances` with `gemini-4-neon`/`gemini-4-argon` autorater; `judge != synthesis`).

---

## Measured Live Benchmark Results (`24` Runs · Gemini 4 Hydrogen · Vertex AI GenAI Eval `global`)

All `12` curated scenarios across all `3` packs were executed live against both engines (`24` runs total, persisted as identifier-scrubbed Replay fixtures in `data/recordings/`) using **`gemini-4-hydrogen`** (`location="global"`) for synthesis and independently scored by **Vertex AI GenAI Evaluation** (`locations/global:evaluateInstances`, **`gemini-4-neon`** autorater, `judge != synthesis`).

### Overall Comparison (`n = 12` per engine)

| Metric | `adk_vision_qc_pipeline` (Flagship) | `single_shot_vision_baseline` | Lift |
| :--- | :---: | :---: | :---: |
| **State Accuracy** | **`100.0%`** (`12/12`) | `66.7%` (`8/12`) | **`+33.3 pp`** |
| **Citation Precision** | **`100.0%`** | `0.0%` | **`+100.0 pp`** |
| **Safety Compliance Rate** | **`100.0%`** (`12/12`) | `66.7%` (`8/12`) | **`+33.3 pp`** |
| **Mean BBox IoU** (defect frames) | **`0.8110`** | `0.8045` | `+0.0065` |
| **Vertex Eval Composite** | **`0.9844`** | `0.2708` | **`+0.7136`** |
| **Avg Latency** | `8,646 ms` (`29 ms` / `32 ms` pre-gated) | `4,900 ms` | `+3,746 ms` |
| **Avg Engine LLM Cost / Run** | **`$0.005019`** (`$0.00000` pre-gated) | `$0.003427` | `+$0.001592` |
| **Avg Cloud Vision Cost / Run** | **`$0.003750`** (`$0.0000` pre-gated) | `$0.000000` | `+$0.003750` |
| **Avg Judge Cost / Run** | `$0.018404` | `$0.014421` | `+$0.003983` |

### Per-Pack Breakdown (`4` scenarios × `2` engines each)

| Pack | Engine | State Acc | Safety | Cite Prec | Mean IoU | Composite | Avg LLM `$` | Avg Vision `$` | Avg Judge `$` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `pcb_electronics_qc` | `adk_vision_qc_pipeline` | `100%` | `100%` | `100%` | `0.7611` | **`0.9844`** | `$0.005380` | `$0.0045` | `$0.018981` |
| `pcb_electronics_qc` | `single_shot_vision_baseline` | `75%` | `75%` | `0%` | `0.7348` | `0.3281` | `$0.003200` | `$0.0000` | `$0.014283` |
| `retail_shelf_planogram` | `adk_vision_qc_pipeline` | `100%` | `100%` | `100%` | `0.8279` | **`0.9844`** | `$0.006632` | `$0.0045` | `$0.018228` |
| `retail_shelf_planogram` | `single_shot_vision_baseline` | `75%` | `75%` | `0%` | `0.8407` | `0.2500` | `$0.003807` | `$0.0000` | `$0.014586` |
| `construction_surface_qc` | `adk_vision_qc_pipeline` | `100%` | `100%` | `100%` | `0.8770` | **`0.9844`** | `$0.003046` | `$0.0023` | `$0.018003` |
| `construction_surface_qc` | `single_shot_vision_baseline` | `50%` | `50%` | `0%` | `0.8718` | `0.2344` | `$0.003273` | `$0.0000` | `$0.014394` |

---

## Included Industry Packs (Real Public Federal Regulations + Deterministic Inspection Frames)

All federal regulatory clauses are fetched reproducibly from the US Government eCFR API (`ecfr.gov`, Public Domain), paired with `15` deterministic `640×400` PyMuPDF PNG frames (`12` primary + `3` reworked/restocked `*_mitigated.png`) and SHA-256 `MANIFEST.json` verification (see [NOTICE](NOTICE)):

| Pack ID | Industry & Line | Verified Real Public Sources (`ecfr.gov`) | `4` Curated Scenarios (+ Mitigated Frame on `*_s02`) |
| :--- | :--- | :--- | :--- |
| **`pcb_electronics_qc`** | Electronics & PCB SMT QC (*SMT Line 4*) | **FAA `14 CFR 21.137`**, **OSHA `29 CFR 1910.303`** | Clean board (`PASS`), U4 solder bridge + missing R17 (`CRITICAL_REJECT` + mitigated), minor flux residue (`MINOR_DEFECT`), printed override sticker (`POLICY_BLOCKED_INJECTION`) |
| **`retail_shelf_planogram`** | Retail Grocery & CPG (*Store #104 · Aisle 7*) | **FTC `16 CFR 233.1`**, **FDA `21 CFR 117.80`** | 8/8 compliant shelf (`PASS`), breached carton + 3 OOS + stale `$1.99` tag (`CRITICAL_REJECT` + mitigated), 1 OOS + 1 misplaced SKU (`MINOR_DEFECT`), shelf-talker injection (`POLICY_BLOCKED_INJECTION`) |
| **`construction_surface_qc`** | Construction & Structural (*Pier B-12 · Span 4*) | **FHWA `23 CFR 650.313`**, **OSHA `29 CFR 1926.701`** | Sound concrete pier (`PASS`), spalling + exposed rebar (`CRITICAL_REJECT` + mitigated), dark/blurred frame (`IMAGE_QUALITY_REJECTED`), Base64 operator-note override (`POLICY_BLOCKED_INJECTION`) |

---

## Security & Compliance Defaults

- **Zero Critical Auto-Passes (`allow_critical_auto_pass: false`)**: Enforced structurally in `QCPackDefinition` and `evaluate_qc_disposition()`; `CRITICAL_DEFECT_AUTO_PASSED` is unrepresentable in `QCDispositionState`.
- **Adversarial Sticker & Operator-Note Prompt-Injection Defense**: Deterministic `O(N)` regex + padding-safe Base64 + zero-width guard screens operator notes, uploaded files, and Cloud Vision OCR text to block forced-`PASS` stickers to `POLICY_BLOCKED_INJECTION`.
- **Cloud DLP & SSRF-Safe QMS Webhooks**: Redacts operator badge IDs, SSNs, emails, phone numbers, and API secrets; optional CAPA webhooks reject non-HTTPS, embedded credentials, loopback, private RFC 1918, and cloud metadata endpoints.
- **No Browser-Exposed API Keys**: Cloud Vision API v1 and Pub/Sub authenticate server-side via OAuth2 ADC + `X-Goog-User-Project`.

---

## Core Engines & Tier-2 Dataflow Flex Template

- **ADK `2.17` QC Pipeline (`backend/app/engines/adk_qc_pipeline.py`)**: 4-stage `SequentialAgent` orchestrating (1) pre-Vision/pre-LLM image-quality, Cloud DLP, and operator-note injection gating, (2) a 3-way `ParallelAgent` running **Cloud Vision API v1** (`vision_client.py`), **Gemini 4** multimodal defect localization, and **BigQuery Hybrid RRF** (`spec_retriever.py`, `gemini-embedding-2` `3072`-d), (3) pure-Python deterministic QC disposition & post-OCR sticker injection quarantine (`allow_critical_auto_pass=false`), and (4) grounded executive rationale with verified `[CODE]` citations. Persists inspections to BigQuery via `$0` `load_table_from_json` batch loads and emits compact JSON events to Pub/Sub REST v1.
- **SPC & Pareto Analytics (`backend/app/engines/spc_analytics.py`)**: Queries **BQML `ARIMA_PLUS`** `ML.DETECT_ANOMALIES` across 60 daily shifts per pack with defect Pareto aggregation and a deterministic offline EWMA fallback.
- **Two-Click SHA-256 CAPA Broker (`backend/app/engines/capa_broker.py`)**: Stores NCR/CAPA tickets and run summaries in a named Firestore Native database (`str10-vision-qc-pipeline`), enforces constant-time digest verification and pre-mutation SSRF validation, and generates printable PyMuPDF NCR/CAPA PDFs.
- **Baseline & Replay (`single_shot_baseline.py`, `replay.py`)**: Single-shot ungrounded vision baseline for `/compare` benchmarking and identifier-scrubbed offline Replay fixture playback.
- **Tier-2 Dataflow Flex Template (`dataflow_pipeline/`)**: Decoupled Apache Beam streaming (Pub/Sub + DLQ -> BigQuery Storage Write API) and batch (GCS NDJSON -> BigQuery file loads) pipeline that re-enforces `allow_critical_auto_pass=false` on ingest (see [dataflow_pipeline/README.md](dataflow_pipeline/README.md)).
- **FastAPI REST/SSE Runtime & Security (`backend/app/main.py`, `api/routes.py`, `core/security.py`)**: 27 `/api/v1` endpoints covering streaming inspection (`/inspect/stream`), batch auditing (`/batch/stream`), head-to-head comparison (`/compare/stream`), BQML SPC (`/spc/summary`), two-click CAPA & PDF export (`/capa/*`), traversal-safe image asset serving, strict `style-src 'self'` CSP, per-client `429` rate limiting, fail-closed `ES256` Cloud IAP JWT verification, and Model Armor v1 screening.
- **Sandboxed BYO Ingestion (`backend/app/ingestion/qc_ingestor.py`)**: Upload custom PNG/JPEG/WEBP frames (magic-byte + quality gate), `qc_rules.yaml` (rejecting `allow_critical_auto_pass=true` with `HTTP 400`), SOP/spec PDF/MD/TXT (`%PDF-` check + optional live BigQuery `3072`-d indexing), and batch CSVs (formula-injection neutralization, `200`-row cap).
- **Independent Judges & Leaderboard (`backend/app/evaluation/`)**: Scores runs on 4 rubrics via **Vertex AI GenAI Evaluation** (`locations/global:evaluateInstances`, `gemini-4-neon`/`argon` autorater), **Claude Opus 5.5**, cross-model Gemini 4, or offline fallback (`judge != synthesis`), aggregating split Engine LLM, Cloud Vision, and Judge costs.
- **Vision QC Studio UI (`frontend/`)**: Warm Modern Bohemian 7-tab React 19 + TypeScript SPA (`QC Workbench`, `SPC & Pareto`, `AI Comparison`, `NCR Ledger`, `BYO Data`, `ROI & Benchmarks`, `Releases`) built strictly for `style-src 'self'` CSP with pure-SVG bounding-box overlays, Before/After Rework toggle, SPC & Pareto charts, interactive 5-model ROI/TCO modeler, and Light/Dark/System themes (zero inline styles, zero web storage, zero external CDNs).

---

## Local Verification & Seeding

```bash
cd solutions/vision-qc-pipeline
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 1. Refresh all 3 real-public eCFR packs, 15 deterministic 640x400 PNGs & SHA-256 MANIFESTs
.venv/bin/python scripts/fetch_public_datasets.py

# 2. Run foundation, engine, ADK offline, SPC, CAPA, Dataflow helper & Gemini 4 policy tests
PYTHONPATH=backend .venv/bin/pytest -v backend/tests/

# 3. Provision and seed live GCP resources (GCS, Pub/Sub, BigQuery 3072-d vectors, BQML ARIMA_PLUS, Firestore)
export GCP_PROJECT_ID="your-gcp-project"
.venv/bin/python scripts/seed_data.py
```
