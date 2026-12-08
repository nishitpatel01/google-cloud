# Self-Correcting Agentic Lakehouse, BI & MLOps CT on Google Cloud

**Replace multi-day analytics backlogs and silently decaying predictive models with a self-correcting Google ADK `LoopAgent`, open BigLake Parquet federation, native BigQuery ML (`AI.FORECAST`, `AI.KEY_DRIVERS`, `ML.EXPLAIN_PREDICT`), and fairness-gated Continuous Training (CT).**

![Status: Production Ready (v0.6.0)](https://img.shields.io/badge/status-Production%20Ready%20(v0.6.0)-34A853.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%204%20%C2%B7%20ADK%202.16%20%C2%B7%20BigQuery%20%C2%B7%20BigLake%20%C2%B7%20BQML%20%C2%B7%20Cloud%20Workflows%20%C2%B7%20Cloud%20Run-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%243%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## The Problem This Solves

Enterprise analytics and ML teams face two compounding failures: business stakeholders wait **2–5 days** in SQL queues for multi-table root-cause analyses and forecasts while naive NL2SQL assistants silently double-count revenue via 1:N join fan-out or run unbounded table scans; meanwhile, production predictive models silently degrade under covariate drift without explainable per-account drivers or automated safety-gated retraining.

| Operational Domain | Analytics / MLOps Bottleneck | Manual Baseline | How the Agentic Lakehouse Solves It |
| :--- | :--- | :---: | :--- |
| **Retail & CPG Margin & Demand** | Unifying open BigLake Parquet POS tables with product costs and distribution hubs to diagnose margin compression and forecast SKU demand. | **4–8 hrs** (`$420` / deep-dive) | Runs a bounded 3-iteration ADK `LoopAgent` with mandatory dry-run byte caps, anti-fan-out critique, **`AI.KEY_DRIVERS`**, and **`AI.FORECAST` (`TimesFM 2.0`)**. |
| **Telecom & B2B SaaS Churn MLOps** | Black-box churn scores lack actionable explanations and silently decay under pricing/usage drift, risking `2–5%` annual ARR. | **6 hrs** (`$500` / audit) | Trains fairness-by-design calibrated BQML `LOGISTIC_REG` models registered in Vertex AI, renders **`ML.EXPLAIN_PREDICT`** Shapley waterfalls, tracks PSI/JS drift, and gates Challenger retrains on ROC-AUC and demographic parity. |
| **Corporate FP&A Variance Bridge** | Multi-quarter P&L variance bridges across open Parquet ERP/filing extracts require strict read-only auditability and zero hallucinated totals. | **6 hrs** (`$480` / bridge) | Queries BigLake Parquet SEC filings with read-only SQL guards and verifies every dollar/percentage figure in executive narratives against exact BigQuery result cells. |

---

## Target Business & Technical Impact

- **Bounded Self-Correcting SQL (`Max 3 Iterations`)**: Every query passes AST/token read-only validation, mandatory `dry_run=True` byte-cap enforcement (`MAX_BYTES_BILLED`), anti-join-fan-out verification, and $\mathcal{O}(|C| + |R|)$ numeric grounding before results reach executives.
- **Fairness-by-Design Continuous Training (CT)**: Protected attributes (`gender`, `senior_citizen`) are excluded from BQML model training features and retained exclusively for post-hoc demographic parity auditing (`max_fpr_gap <= 0.10`, `max_tpr_gap <= 0.12`) before two-click Vertex AI Model Registry promotion.
- **Gemini 4 Frontier Catalog + Claude Opus 5.5 ROI Modeling**: Defaults to Vertex AI **`gemini-4-hydrogen`** (`location="global"`) with full Gemini 4 family (`hydrogen`, `neon`, `argon`, `carbon`), **Anthropic Claude Opus 5.5**, and legacy Gemini 2.5 support.
- **Serverless Economics (`$0–$3/mo` Idle)**: Scales to zero on Cloud Run (`min-instances=0`), BigQuery on-demand, GCS BigLake Parquet, named Firestore Native DB, and Cloud Workflows—with an optional Tier-2 Enterprise Terraform upgrade path for Dataplex Universal Catalog and Vertex AI Pipelines.

---

## Measured Live Benchmarks (`Gemini 4 Hydrogen` · `Vertex AI GenAI Evaluation`)

All 30 benchmark runs (`15` curated questions across `3` real public datasets × `2` engines) were executed live against BigQuery, BigLake Parquet, and Vertex AI **`gemini-4-hydrogen`**, scored independently by **Vertex AI GenAI Evaluation (`:evaluateInstances`, `judge != synthesis`)**, and scrubbed into zero-credential Replay fixtures under `data/recordings/`:

| Industry Pack | Engine | Runs | SQL Valid | Anti-Fan-Out | Composite Score | Avg Iters | Avg Engine `$` | Avg Judge `$` |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **`retail_margin_demand`** | **ADK Self-Correcting LoopAgent** | `5` | **`100%`** | **`100%`** | **`1.000`** | `1.4` | `$0.0116` | `$0.0076` |
| **`retail_margin_demand`** | Single-Shot NL2SQL Baseline | `5` | `80%` | `60%` | `0.740` | `1.0` | `$0.0052` | `$0.0075` |
| **`saas_churn_shapley_ct`** | **ADK Self-Correcting LoopAgent** | `5` | **`100%`** | **`100%`** | **`1.000`** | `1.0` | `$0.0087` | `$0.0080` |
| **`saas_churn_shapley_ct`** | Single-Shot NL2SQL Baseline | `5` | `80%` | `80%` | `0.880` | `1.0` | `$0.0040` | `$0.0069` |
| **`cfo_variance_iceberg`** | **ADK Self-Correcting LoopAgent** | `5` | **`100%`** | **`100%`** | **`0.780`** | `1.2` | `$0.0129` | `$0.0098` |
| **`cfo_variance_iceberg`** | Single-Shot NL2SQL Baseline | `5` | `80%` | `60%` | `0.730` | `1.0` | `$0.0062` | `$0.0083` |

- **Catching Silent Join Fan-Out (`ret_q02`)**: Single-Shot NL2SQL joined order items directly without `metrics.yaml` pre-aggregation rules, inflating South region gross margin to `$150,856` (`FAILED_SAFE`, `0.400` judge score); the ADK `LoopAgent` pre-aggregated per distribution center and returned the exact `$77,584` margin (`CRITIQUE_PASSED`, `1.000` judge score).
- **Iteration-2 Self-Correction (`ret_q03` / `ret_q04`)**: When initial `AI.FORECAST` (`TimesFM 2.0`) or `AI.KEY_DRIVERS` syntax triggered a BigQuery validation diagnostic, the bounded `LoopAgent` corrected the GoogleSQL on Iteration 2 and achieved `1.000` composite accuracy.

---

## Application Walkthrough

### 1. Self-Correcting ADK `LoopAgent` & `AI.FORECAST` (`TimesFM 2.0`) (`/`)
Trace every iteration of the bounded 3-step Google ADK `LoopAgent` (`SchemaCatalogAgent -> SQLAuthorAgent -> Dry-Run Byte Cap -> StatisticalCriticAgent`) as it catches BigQuery diagnostics on Iteration 1, self-corrects on Iteration 2, verifies every figure against returned SQL rows, and exports reproducible Colab Enterprise (`.ipynb`) notebooks.

![Self-Correcting ADK LoopAgent Rail and AI.FORECAST](docs/images/01_analyst_loop.png)

### 2. Churn Risk, BQML Shapley Explainability & Fairness-Gated Drift CT (`/mlops`)
Inspect per-account `ML.EXPLAIN_PREDICT` Shapley drivers from real IBM Telco Customer Churn data (trained with `gender` and `senior_citizen` strictly excluded), draft Gemini 4 CSM save playbooks, inject live PSI/JS covariate drift shocks, and enforce fail-closed two-click Lead Approve -> Vertex AI Model Registry promotion.

![BQML Shapley Explainability, Live PSI Drift Simulator, and CT Promotion Gate](docs/images/02_mlops_shapley_drift_ct.png)

### 3. Head-to-Head AI Comparison: Catching 1:N Join Fan-Out (`/compare`)
Contrast a naive **Single-Shot NL2SQL Baseline** against the **ADK 2.16 Self-Correcting LoopAgent** on identical lakehouse queries—exposing how single-shot SQL inflates regional gross margin (`$150,856`, `FAILED_SAFE`, Judge `40%`) while the LoopAgent queries BigLake Parquet with pre-aggregated CTEs (`$77,584`, `CRITIQUE_PASSED`, Judge `100%`).

![AI Comparison Lab: Single-Shot Join Fan-Out vs. ADK LoopAgent](docs/images/03_compare_fanout.png)

### 4. Measured Gemini 4 Leaderboard & Tier-1 vs. Tier-2 Monthly TCO Modeler (`/benchmark`)
Review independent Vertex AI GenAI Evaluation scores across all 30 live-recorded benchmarks (splitting `Engine $` from `Judge $`), model monthly GCP TCO & ROI across all 4 **Gemini 4** models (`gemini-4-hydrogen`, `neon`, `argon`, `carbon`), **Anthropic Claude Opus 5.5**, and legacy Gemini 2.5, and export formula-safe Executive Brief CSVs.

![Measured Gemini 4 Evaluation Leaderboard and Tier-1 vs. Tier-2 TCO Modeler](docs/images/04_benchmarks_tco.png)

---

## System Architecture

```mermaid
flowchart TB
  subgraph Client["1. Executive Lakehouse & MLOps Cockpit (React 19 + TypeScript)"]
    AN["Lakehouse Analyst (NL Query · LoopAgent Rail · Charts · SQL Inspector · .ipynb Export)"]
    MLUI["Risk, Shapley & Drift CT Cockpit (At-Risk Accounts · Shapley Waterfall · PSI Simulator · CT Gate)"]
  end

  subgraph Edge["2. Cloud Run Runtime & Guardrails"]
    API["FastAPI HTTP & SSE Runtime · Strict CSP · Read-Only SQL Guard · Mandatory Dry-Run Byte Cap"]
    CRIT["Deterministic StatisticalCritic (Anti-Join-Fan-Out · Empty-Slice · Numeric Grounding)"]
  end

  subgraph Agents["3. Google ADK 2.16 Self-Correcting LoopAgent (Max 3 Iterations)"]
    CAT["SchemaCatalogAgent (BigQuery INFORMATION_SCHEMA + BigLake + metrics.yaml)"]
    SQLA["SQLAuthorAgent (GoogleSQL · AI.FORECAST · AI.KEY_DRIVERS · ML.EXPLAIN_PREDICT)"]
  end

  subgraph Data["4. Open Lakehouse, BQML & Automated CT Plane"]
    GCS["GCS Apache Parquet Open Lakehouse Files"]
    BQ["BigQuery + BigLake Dataset (External Parquet + Native Tables + BQML Models)"]
    FS["Dedicated Firestore Native DB (Drift State, CT Gate & Promotion Ledger)"]
    WF["Cloud Workflows CT Pipeline (Champion vs Challenger ROC-AUC & Fairness Gate)"]
    EVAL["Independent Judges: Vertex AI GenAI Eval · Claude Opus 5.5 · Gemini 4"]
  end

  Client -->|"HTTPS + SSE"| API
  API --> CAT
  CAT --> SQLA
  SQLA -->|"Dry-Run <= MAX_BYTES_BILLED"| BQ
  GCS -->|"BigLake Parquet"| BQ
  BQ --> CRIT
  CRIT -->|"Retry w/ Diagnostic"| SQLA
  CRIT -->|"Verified Result + .ipynb"| API
  MLUI -->|"PSI/JS Drift & CT Gate"| API
  API --> FS
  API --> WF
  WF --> BQ
  API --> EVAL
```

---

## Included Industry Packs (Real Public Data)

Full third-party licenses and attributions live in [NOTICE](NOTICE).

| Pack ID | Industry & Persona | Real Public Data Sources Curated | Curated Records | BigLake Parquet |
| :--- | :--- | :--- | :---: | :---: |
| **`retail_margin_demand`** | Retail & CPG (*VP Merchandising / BI Director*) | **Google BigQuery Public Data — theLook eCommerce** (`Apache 2.0`) | `6,500` order items · `5,092` products · `2,247` weekly KPIs | Yes (`retail_pos_biglake`) |
| **`saas_churn_shapley_ct`** | Telecom & B2B SaaS (*CRO / Head of MLOps*) | **IBM Telco Customer Churn** (`Apache 2.0`) | `7,043` accounts (`80/20` deterministic train/eval split) | Native + Parquet (`churn_customers`) |
| **`cfo_variance_iceberg`** | Financial Services & FP&A (*CFO / VP FP&A*) | **SEC EDGAR XBRL Company Facts** (*US Gov Public Domain*, 8 public issuers) | `112` quarterly SEC 10-Q/10-K filings (`2022–2026`) | Yes (`cfo_edgar_filings_biglake`) |

---

## Project Structure

```text
solutions/lakehouse-mlops/
├── Dockerfile                          # Multi-stage non-root container (Node 22 SPA + Python 3.12 UID 10001)
├── NOTICE                              # Public dataset licenses & attributions
├── .env.example                        # Local runtime configuration template
├── deploy/cloudrun.env.example         # Cloud Run deployment configuration template
├── backend/
│   ├── requirements.txt                # Direct Python dependencies (ADK 2.16, PyArrow, BQ, FastAPI)
│   ├── requirements.lock               # Pinned production container dependencies (70 packages)
│   ├── app/
│   │   ├── main.py                     # FastAPI entrypoint, security middleware & safe SPA static mounting
│   │   ├── api/routes.py               # 18 HTTP & SSE endpoints (/analyze, /compare, /mlops, /ingest, /tco)
│   │   ├── core/
│   │   │   ├── models.py               # Domain contracts & fail-closed MLOps CT / LoopAgent FSMs
│   │   │   ├── sql_guard.py            # AST/token read-only GoogleSQL validator & dry-run byte cap
│   │   │   ├── sql_critic.py           # Anti-join-fan-out detector & O(|C|+|R|) numeric verifier
│   │   │   ├── drift_metrics.py        # O(B) PSI / JS drift detector, simulator & fairness gate
│   │   │   ├── security.py             # Strict CSP, rate limiter, ES256 Cloud IAP JWT & Model Armor REST
│   │   │   ├── config.py               # Runtime settings, Gemini 4 + Claude Opus 5.5 catalog
│   │   │   ├── pricing.py              # Per-query cost & Tier-1 vs. Tier-2 Monthly TCO/ROI modeler
│   │   │   ├── gcp_clients.py          # Lazy thread-safe BigQuery, Vertex AI, Firestore, Workflows & GCS pool
│   │   │   ├── stage_emitter.py        # Async SSE telemetry emitter for LoopAgent iteration tracking
│   │   │   └── attribution.py          # Resource naming & FinOps attribution helpers
│   │   ├── engines/
│   │   │   ├── schema_introspector.py  # Dynamic INFORMATION_SCHEMA + BigLake + metrics.yaml introspector
│   │   │   ├── safe_bq_runner.py       # Read-only GoogleSQL executor with dry-run byte cap & cache_hit
│   │   │   ├── adk_analyst_loop.py     # Google ADK 2.16 Self-Correcting LoopAgent (max 3 iterations)
│   │   │   ├── single_shot_baseline.py # Single-Shot NL2SQL baseline for head-to-head comparison
│   │   │   ├── notebook_exporter.py    # Verified Colab Enterprise (.ipynb) notebook generator
│   │   │   ├── bqml_explain.py         # BQML ML.EXPLAIN_PREDICT Shapley engine & Gemini 4 CSM drafter
│   │   │   ├── drift_ct_runner.py      # PSI/JS drift simulator, CT retrain & Firestore approval ledger
│   │   │   └── replay.py               # Identifier-scrubbed Replay recorder & SSE fixture player
│   │   ├── evaluation/
│   │   │   ├── judge.py                # Vertex AI GenAI Eval (:evaluateInstances), Claude Opus 5.5 & Gemini judges
│   │   │   └── leaderboard.py          # Deterministic recording aggregator (zero hardcoded benchmarks)
│   │   ├── ingestion/
│   │   │   ├── dlp_guard.py            # Cloud DLP PII redaction + offline deterministic scrubber
│   │   │   └── dataset_ingestor.py     # CSV/Parquet upload validator, DLP preview & metrics.yaml checker
│   │   └── packs/loader.py             # Declarative pack.yaml / metrics.yaml / SHA-256 MANIFEST loader
│   └── tests/                          # 42 offline TDD, API security, AST label, Replay & IaC guardrail tests
├── frontend/                           # React 19 + TypeScript Executive Lakehouse & MLOps Cockpit SPA
│   ├── src/
│   │   ├── pages/                      # Analyst, Risk & Drift CT, AI Comparison, BYO Data, ROI/TCO & Releases
│   │   ├── components/                 # Shell, LoopAgent Rail, pure SVG Charts/Shapley/Drift, SQL Inspector
│   │   ├── api/client.ts               # Typed REST + SSE streaming & Colab .ipynb export client
│   │   └── styles/                     # Strict-CSP Warm Modern Bohemian design tokens & layout CSS
│   └── tests/frontend.test.ts          # 6 frontend unit, CSV formula-safety & strict-CSP guardrail suites
├── packs/
│   ├── retail_margin_demand/           # pack.yaml + metrics.yaml + corpus (Parquet + JSON + MANIFEST)
│   ├── saas_churn_shapley_ct/          # pack.yaml + metrics.yaml + corpus (Parquet + JSON + MANIFEST)
│   └── cfo_variance_iceberg/           # pack.yaml + metrics.yaml + corpus (Parquet + JSON + MANIFEST)
├── infra/
│   ├── sql/bigquery_schema.sql         # BigQuery native & BigLake external Parquet DDL
│   ├── sql/bqml_churn_training.sql     # Fairness-by-design BQML classifier + Vertex AI Model Registry SQL
│   ├── workflows/acc02-ct-retrain.yaml # Champion vs. Challenger CT & equity gate Cloud Workflow
│   └── terraform/                      # Modular Tier-1 Serverless & Tier-2 Enterprise Terraform IaC
├── docs/images/                        # Verified README walkthrough screenshots (excluded from container builds)
├── data/
│   ├── recordings/                     # 30 scrubbed live Gemini 4 Replay fixtures + 25 BQML Shapley snapshots
│   └── releases.json                   # Structured release notes metadata
└── scripts/
    ├── deploy.sh                       # Turnkey Cloud Run, BigLake, Firestore, Workflows & Model Armor deployer
    ├── teardown.sh                     # Safe cleanup (--purge-data optional)
    ├── inventory_resources.sh          # One-command Cloud Asset Inventory + Model Armor discovery/audit
    ├── provision_model_armor.py        # Dedicated $0/mo Model Armor guardrail provisioner
    ├── fetch_public_datasets.py        # Reproducible live public dataset curator
    ├── seed_data.py                    # Idempotent GCS BigLake Parquet, BigQuery & BQML seeder
    └── record_live_benchmarks.py       # Reproducible live Gemini 4 + Vertex AI GenAI Eval fixture recorder
```

---

## API Reference

| Method & Path | Purpose |
| :--- | :--- |
| `GET /health` | Container liveness, active mode (`replay` / `live`), and pack readiness. |
| `GET /api/v1/meta` | Returns engines, Gemini 4 + Claude Opus 5.5 catalog, `MAX_BYTES_BILLED`, and guardrail status. |
| `GET /api/v1/packs` & `GET /api/v1/packs/{pack_id}/schema` | Lists all 3 industry packs (`15` questions) and introspects live `INFORMATION_SCHEMA` / BigLake + `metrics.yaml`. |
| `POST /api/v1/analyze/stream` | Streams SSE LoopAgent iterations, dry-run byte telemetry, chart spec, verified SQL & optional judge scores. |
| `POST /api/v1/compare/stream` | Runs **Single-Shot NL2SQL Baseline** vs. **ADK Self-Correcting LoopAgent** concurrently over SSE. |
| `POST /api/v1/notebook/export` | Generates a downloadable, project-scrubbed Colab Enterprise `.ipynb` notebook. |
| `GET /api/v1/mlops/accounts` & `POST /api/v1/mlops/csm-draft` | Returns `ML.EXPLAIN_PREDICT` Shapley at-risk accounts and drafts tailored Gemini 4 CSM save emails. |
| `GET /api/v1/mlops/drift` | Computes per-feature PSI & Jensen-Shannon divergence across baseline vs. simulated drift distributions. |
| `POST /api/v1/mlops/ct/{retrain,approve,promote}` & `GET /api/v1/mlops/ct/runs` | Executes Champion/Challenger ROC-AUC + fairness gate and fail-closed two-click Vertex AI Model Registry promotion. |
| `POST /api/v1/ingest/upload` & `POST /api/v1/ingest/validate-metrics` | Validates CSV/Parquet uploads with Cloud DLP PII scrubbing and checks customer `metrics.yaml` glossaries. |
| `GET /api/v1/benchmarks/summary` & `POST /api/v1/tco/estimate` | Aggregates recorded evaluations and models Tier-1 vs. Tier-2 Monthly GCP TCO across Gemini 4 & Claude Opus 5.5. |
| `GET /api/v1/releases` | Returns structured release notes for the in-app Releases tab. |

---

## Quickstart (Local Verification)

```bash
cd solutions/lakehouse-mlops

# 1. Create an isolated Python virtual environment and install dependencies
uv venv .venv --python python3
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 2. Run backend unit & security tests
PYTHONPATH=backend .venv/bin/pytest backend/tests -v

# 3. Install frontend dependencies, verify strict-CSP tests, and build the SPA
cd frontend && npm install && npm test && npm run build && cd ..

# 4. Launch the interactive Cockpit locally in zero-cost Replay mode
DEMO_MODE=replay PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

---

## Deploying to Google Cloud (< 15 Minutes)

### Option A: Turnkey Script Deployment (Tier-1 Serverless + Optional Replay Sandbox)

```bash
cd solutions/lakehouse-mlops
cp deploy/cloudrun.env.example deploy/cloudrun.env   # Set GCP_PROJECT_ID & IAP_MEMBERS
./scripts/deploy.sh --dry-run                        # Preview APIs, IAM, BigLake, Workflows & Cloud Run plan
./scripts/deploy.sh --yes                            # Build, seed BigLake/BQ/BQML, provision Model Armor & deploy
```

### Option B: Modular Terraform IaC (`infra/terraform/`)

```bash
cd solutions/lakehouse-mlops/infra/terraform
cp terraform.tfvars.example terraform.tfvars         # Set project_id, container_image & iap_members
terraform init
terraform plan                                       # Set enable_enterprise_scale=true for Tier-2 Dataplex & warm Cloud Run
terraform apply
```

### Discovery & Clean Teardown

```bash
GCP_PROJECT_ID=your-gcp-project-id ./scripts/inventory_resources.sh
./scripts/teardown.sh --dry-run                      # Preview resource deletion
./scripts/teardown.sh --yes                          # Delete Cloud Run, Workflows, Artifact Repo & SAs (--purge-data for BQ/GCS/Firestore)
```
