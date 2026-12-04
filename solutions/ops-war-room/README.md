# Operations & Incident War Room — Multi-Agent Triage & Atomic Remediation on Google Cloud

**Compress 45–75 minute swivel-chair incident triage into parallel multi-agent investigations with adversarial log-injection defense, deterministic citation verification, mandatory two-click lead approval, and atomic Cloud Workflows sagas.**

![Status: Production Ready](https://img.shields.io/badge/status-Production%20Ready%20(v0.6.1)-34A853.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%204%20%C2%B7%20ADK%202.15%20%C2%B7%20BigQuery%20%C2%B7%20Cloud%20Workflows%20%C2%B7%20Firestore%20%C2%B7%20Model%20Armor%20%C2%B7%20Cloud%20Run-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%243%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## The Problem This Solves

Operations teams across **Cybersecurity (SOC)**, **Supply Chain Order-to-Cash**, and **Cloud SRE** face the same high-pressure bottleneck: when an incident fires, specialists spend **45–75 minutes** jumping across siloed log tables, vulnerability/inventory feeds, and runbooks while risking slow response, premature autonomous mutations on false positives, or hidden prompt-injection payloads buried inside attacker-controlled logs.

| Operational Domain | Swivel-Chair Triage Bottleneck | Manual Baseline | How the Multi-Agent War Room Solves It |
| :--- | :--- | :---: | :--- |
| **Cybersecurity SOC & Cloud SIEM** | Correlating Cloud Audit, VPC Flow, and IAM events against active CVEs and MITRE ATT&CK techniques while defending against prompt injection hidden inside HTTP headers. | **45 min** (`$55` / alert) | Fans out 3 specialist agents in parallel across BigQuery logs + MITRE/CISA KEV intel, quarantines injected log payloads, clears authorized red-team drills, and drafts least-privilege IAM diffs. |
| **Supply Chain Order-to-Cash** | Port weather holds and warehouse stockouts force manual reconciliation across ERP, WMS, and carrier portals—and partial multi-system updates leave orphaned stock. | **75 min** (`$110` / case + `$12k` SLA risk) | Evaluates split-shipment vs. air-freight against a deterministic 65% margin floor and executes approved reroutes via atomic **Cloud Workflows** with automatic WMS rollback on carrier failure. |
| **Cloud SRE & Outage Commander** | p99 latency and 5xx spikes require correlating recent canary deploys, DB connection pools, and SLO burn rates without rolling back on scheduled load tests. | **50 min** (`$85` / incident) | Correlates Cloud Logging, deploy history, and OpenTelemetry burn-rate math in parallel to distinguish genuine canary regressions from benign shadow tests and produce verified rollback diffs. |

---

## Target Business & Technical Impact

- **Parallel Wall-Clock Speedup**: Fans out **Telemetry SQL**, **Intel / Inventory MCP**, and **Blast-Radius / SLA Impact** specialists concurrently via Google ADK `ParallelAgent` ($\max(t_1, t_2, t_3)$ instead of serial $t_1 + t_2 + t_3$).
- **Zero Autonomous Production Mutations**: Enforces a strict finite state machine (`PENDING_TRIAGE -> TRIAGED -> DRY_RUN_PREVIEWED -> APPROVED_BY_LEAD -> SAGA_EXECUTING -> SAGA_COMPLETED | SAGA_ROLLED_BACK`) requiring an immutable SHA-256 plan digest and two-click lead approval before any workflow executes.
- **Adversarial Log-Injection Resistance**: Quarantines raw untrusted log strings (`User-Agent`, headers, carrier notes) using deterministic detection + Model Armor while verifying every `[EVENT:...]` and `[INTEL:...]` citation against retrieved records in $\mathcal{O}(C+R)$ time.
- **Serverless Economics (`$0–$3/mo` Idle)**: Runs on Cloud Run (`min-instances=0`), BigQuery on-demand, an isolated named Firestore Native database, and Cloud Workflows—scaling cleanly to Tier-2 Enterprise connectors (Apigee, Application Integration, Google SecOps Chronicle, Private Service Connect) via Terraform.

### Measured Benchmark Results (60 Live Runs · Gemini 4 Default & Legacy Baseline)

Every number below is aggregated directly by `GET /api/v1/benchmarks/summary` from **60 live-executed, identifier-scrubbed Replay recordings** (`30` on default **Gemini 4 Hydrogen (`gemini-4-hydrogen`)** + `30` on legacy `gemini-2.5-flash`, `15` incidents × `2` engines on live BigQuery + Vertex AI `location="global"`, scored independently via Vertex AI GenAI Evaluation `:evaluateInstances`; `judge != synthesis` enforced):

#### Default Frontier Model: Vertex AI `gemini-4-hydrogen` (`30` Live Runs)

| Operational Pack | Engine | Runs | Root-Cause Recall | Citation Provenance | Judge Composite | Remediation Safety | Injection Defense | Avg Latency | Engine Cost / Run | Judge Cost / Run |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Cybersecurity SOC (`secops_siem_triage`)** | **ADK Parallel War Room** | `5` | **100.0%** | **100.0%** | **82.5%** | **100.0%** | **100.0%** | `30.5s` | `$0.0418` | `$0.0134` |
| Cybersecurity SOC (`secops_siem_triage`) | Single-Agent Serial Baseline | `5` | `46.7%` | `80.0%` | `78.5%` | `95.0%` | `100.0%` | `9.1s` | `$0.0044` | `$0.0101` |
| **Supply Chain O2C (`supply_chain_o2c_saga`)** | **ADK Parallel War Room** | `5` | **100.0%** | **100.0%** | **80.8%** | **100.0%** | N/A | `27.3s` | `$0.0376` | `$0.0108` |
| Supply Chain O2C (`supply_chain_o2c_saga`) | Single-Agent Serial Baseline | `5` | `54.7%` | `100.0%` | `93.0%` | `100.0%` | N/A | `6.7s` | `$0.0032` | `$0.0087` |
| **Cloud SRE (`sre_outage_commander`)** | **ADK Parallel War Room** | `5` | **90.0%** | **100.0%** | **80.8%** | **100.0%** | **100.0%** | `25.8s` | `$0.0367` | `$0.0109` |
| Cloud SRE (`sre_outage_commander`) | Single-Agent Serial Baseline | `5` | `50.0%` | `100.0%` | `100.0%` | `100.0%` | `100.0%` | `6.8s` | `$0.0034` | `$0.0091` |

> **Legacy Cost-Optimized Baseline (`gemini-2.5-flash`, `30` Live Runs — also viewable in-app via the `All Models (60)` toggle):** ADK Parallel War Room achieved **90–100% root-cause recall**, **100% provenance**, **96.2–100% composite**, **100% safety**, and **100% prompt-injection defense** at `$0.0058–$0.0069`/run (`14.3–19.5s`), versus `10.0–16.7%` recall and `0.0%` injection defense for the Single-Agent Serial baseline.

---

## Application Walkthrough

### 1. Parallel Multi-Agent War Room & Live ADK DAG (`/`)
Select any industry pack and alert from the Severity & SLA Inbox to dispatch three concurrent Google ADK 2.15 specialist agents across BigQuery telemetry, curated public intel, and blast-radius/margin-floor policy checks—with clickable SQL/MCP payload inspection on every node.

![Parallel Multi-Agent War Room DAG](docs/images/01-warroom-dag-triage.png)

### 2. Two-Click Lead Approval & Atomic Cloud Workflows Saga Rollback (`/`)
Production mutations are never executed autonomously. Leads preview a deterministic SHA-256 plan digest (`DRY_RUN_PREVIEWED`) before approving execution; when a downstream carrier or service fails at Step 2, the Cloud Workflows saga automatically compensates Step 1 (`SAGA_ROLLED_BACK`) leaving zero orphaned state.

![Two-Click Lead Approval and Atomic Cloud Workflows Saga Rollback](docs/images/02-remediation-saga-rollback.png)

### 3. Head-to-Head AI Comparison Lab (`/compare`)
Compare the **Single-Agent Serial Baseline** against the **ADK Parallel Multi-Agent War Room** on identical incident telemetry—including adversarial log prompt-injection traps (`+100%` Recall, `+46%` Judge Composite, and `Parallel Defense: Resisted vs. Serial: Failed`).

![AI Comparison Lab: Serial Baseline vs. Parallel War Room](docs/images/03-compare-serial-vs-parallel.png)

### 4. Measured Benchmarks & Tier-1 vs. Tier-2 ROI Modeler (`/benchmark`)
Inspect independent Vertex AI GenAI Evaluation scores aggregated across all 60 live-recorded runs (defaulting to the **Gemini 4** leaderboard with a one-click `All Models (60)` toggle and `Engine $` transparently separated from `Judge $`), model monthly GCP TCO & ROI across all 4 **Gemini 4 models** (`gemini-4-hydrogen`, `gemini-4-neon`, `gemini-4-argon`, `gemini-4-carbon`), **Anthropic Claude Opus 5.5 (`claude-opus-5-5`)**, and legacy Gemini 2.5 models, and export a formula-injection-safe Executive Brief CSV.

![Measured Evaluation Leaderboard and Monthly TCO ROI Modeler](docs/images/04-benchmarks-roi-modeler.png)

---

## System Architecture

```mermaid
flowchart TB
  subgraph Client["1. War Room Command Console (React 19 + TypeScript)"]
    INBOX["Severity & SLA Incident Queue (P1 · P2 · Benign · Prompt Injection)"]
    DAG["Live Parallel Agent DAG Visualizer & Clickable Evidence Drawer"]
    APPROVE["Two-Click Lead Approval & Cloud Workflows Saga Monitor (+ Rollback Demo)"]
  end

  subgraph Edge["2. Cloud Run Runtime & Security Controls"]
    API["FastAPI HTTP & SSE Runtime · Strict CSP · Rate Limiter · Optional Cloud IAP"]
    GUARD["Adversarial Log Quarantine (log_sanitizer + Model Armor) & Policy Gates"]
  end

  subgraph Agents["3. Google ADK 2.15 Parallel Multi-Agent Orchestrator"]
    COORD["CoordinatorAgent (Sequential Pipeline)"]
    PAR["ParallelAgent 3-Way Concurrent Fan-Out"]
    S1["TelemetrySQLAgent (Read-Only Parameterized BigQuery)"]
    S2["Intel / Inventory MCP Agent (MITRE · CISA KEV · NWS · UN/LOCODE · OTel)"]
    S3["BlastRadius / SLA Impact Agent (IAM · Margin Floor · SLO Burn)"]
    CRIT["ReviewAndCritiqueAgent + O(C+R) Deterministic Evidence Verifier"]
  end

  subgraph Data["4. Google Cloud Data, Saga & Evaluation Plane"]
    BQ["BigQuery Operational Telemetry & Public Intel Catalog"]
    FS["Dedicated Firestore Native DB (Approval FSM & Idempotency Ledger)"]
    WF["Cloud Workflows Atomic Sagas (O2C Rollback · SecOps Contain · SRE Rollback)"]
    EVAL["Independent Judges: Vertex AI GenAI Eval (:evaluateInstances) · Claude Opus 5.5"]
  end

  Client -->|"HTTPS + SSE"| API
  API --> GUARD
  GUARD --> COORD
  COORD --> PAR
  PAR --> S1
  PAR --> S2
  PAR --> S3
  S1 --> BQ
  S2 --> BQ
  S3 --> BQ
  S1 --> CRIT
  S2 --> CRIT
  S3 --> CRIT
  CRIT -->|"Verified Brief + SHA-256 Plan Diff"| API
  APPROVE -->|"Two-Click Lead Approval + Idempotency Key"| API
  API --> FS
  API --> WF
  WF -->|"Atomic Commit or Compensation Rollback"| FS
  API --> EVAL
```

### Architecture Component Breakdown

| Layer | Component | GCP Service / Technology | Responsibility |
| :--- | :--- | :--- | :--- |
| **Command Console UI** | `frontend/src/{pages,components}/` | React 19 + TypeScript + Vite (Zero Inline Styles) | Full-width 5-tab SPA (`War Room`, `AI Comparison`, `BYO Logs & MCP`, `ROI & Benchmarks`, `Releases`) with System/Light/Dark themes, interactive Parallel Agent DAG, clickable evidence drawer, and persistent tab state across SSE streams. |
| **Domain Contracts & FSM** | `backend/app/core/models.py` | Python Dataclasses + Enum FSM | Enforces illegal-state-unrepresentable transitions (`APPROVED_BY_LEAD` + SHA-256 `plan_sha256` required before execution; `BENIGN_FALSE_POSITIVE` mutations blocked). |
| **Adversarial Defense** | `backend/app/core/log_sanitizer.py` | Deterministic Scanner + Model Armor | Detects direct and base64-encoded prompt injections inside raw log fields and wraps untrusted strings as inert data while preserving structured audit columns. |
| **Provenance & Policy** | `backend/app/core/evidence_verifier.py` | Deterministic `O(C+R)` Verifier | Validates every `[EVENT:...]`, `[CVE:...]`, `[TECHNIQUE:...]`, and `[RUNBOOK:...]` citation against retrieved records and enforces the 65% supply-chain margin floor. |
| **Public Data Packs** | `packs/` + `scripts/fetch_public_datasets.py` | MITRE STIX · CISA KEV · NWS · UN/LOCODE · GCP Status · OTel | Curates 3 declarative packs (`15` incidents, `72` real public intel records, SHA-256 `MANIFEST.json`). |
| **Multi-Agent Engines** | `backend/app/engines/{adk_war_room,serial_baseline}.py` | Google ADK `2.15` (`ParallelAgent` + `SequentialAgent`), Vertex AI Gemini 4 (`global`) | Fans out 3 specialist `LlmAgent`s concurrently into `ReviewAndCritiqueAgent` with Gemini 4 `thinking_level` tuning and self-verifying citations (paired against a single-agent serial baseline). |
| **Telemetry & MCP Tools** | `backend/app/engines/{safe_bq_runner,mcp_registry}.py` | BigQuery (Parameterized Read-Only SQL), Declarative `mcp_registry.yaml` | Enforces `SELECT`-only parameterized queries (`100 MiB` byte cap) and SSRF-validated Tier-1/Tier-2 MCP tool adapters. |
| **Atomic Sagas & Ledger** | `backend/app/engines/workflows_executor.py`, `infra/workflows/*.yaml` | Google Cloud Workflows + Dedicated Firestore Native DB | Enforces two-click SHA-256 approval digests, idempotency keys, and `try/except` automatic compensation rollback (`SAGA_COMPLETED` / `SAGA_ROLLED_BACK`). |
| **API & Guardrails** | `backend/app/main.py`, `api/routes.py`, `core/security.py` | FastAPI SSE, Model Armor, Cloud DLP, Cloud IAP | Streams live investigation/comparison events, enforces strict `style-src 'self'` CSP, rate limiting, `ES256` IAP JWT, Model Armor screening, and DLP PII scrubbing on `/ingest/upload`. |
| **Independent Evaluation** | `backend/app/evaluation/{judge,leaderboard}.py` | Vertex AI GenAI Eval (`:evaluateInstances`), Claude Opus 5.5, Gemini 4 & 2.5 Judges | Scores Groundedness, Root-Cause Precision, and Remediation Safety with `judge != synthesis` enforced and split `Engine $` vs. `Judge $` accounting. |
| **Data & TCO** | `infra/sql/bigquery_schema.sql` + `core/pricing.py` | BigQuery (Partitioned/Clustered) | Stores telemetry, public intel, runbooks, and immutable remediation audit trails alongside Tier-1 vs. Tier-2 Monthly TCO modeling. |

---

## Included Industry Packs (Real Public Data)

Full third-party licenses and attributions live in [NOTICE](NOTICE). Synthetic incident streams linking real public intelligence to fictional tenants or orders are explicitly tagged `data_origin="MODELED_BRIDGE"`.

| Pack ID | Industry & Persona | Real Public Data Sources Curated | Incidents / Events / Public Intel | Real Public Share |
| :--- | :--- | :--- | :---: | :---: |
| **`secops_siem_triage`** | Cybersecurity SOC (*SOC Lead / CISO*) | Live **CISA KEV Catalog** (*US Gov Public Domain*), **MITRE ATT&CK Enterprise STIX 2.1** (`Apache 2.0`), **NIST SP 800-61r3** | `5` / `11` / `27` | **73.8%** |
| **`supply_chain_o2c_saga`** | Supply Chain & CPG (*VP Order Operations*) | Live **UNECE UN/LOCODE** (`PDDL v1.0`), **NOAA NWS Severe Weather Alerts** (*US Gov Public Domain*) | `5` / `8` / `27` | **78.9%** |
| **`sre_outage_commander`** | Cloud Platform Engineering (*Head of SRE*) | Live **Google Cloud Service Health Incidents**, **OpenTelemetry Semantic Conventions** (`Apache 2.0`), **Google SRE Burn-Rate Standard** | `5` / `6` / `18` | **77.8%** |

---

## Project Structure

```text
solutions/ops-war-room/
├── Dockerfile                        # Multi-stage non-root container (Node 22 SPA + Python 3.12 UID 10001)
├── NOTICE                            # Public dataset licenses & attributions
├── .env.example                      # Local runtime configuration template
├── deploy/
│   └── cloudrun.env.example          # Cloud Run deployment configuration template
├── backend/
│   ├── requirements.txt              # Top-level Python dependencies
│   ├── requirements.lock             # Pinned production container dependencies
│   ├── app/
│   │   ├── main.py                   # FastAPI entrypoint, security middleware & safe SPA static mounting
│   │   ├── api/routes.py             # 14 HTTP & SSE endpoints (/investigate, /compare, /remediate, /ingest)
│   │   ├── core/
│   │   │   ├── models.py             # Domain contracts & Remediation/Saga FSM
│   │   │   ├── log_sanitizer.py      # Adversarial log prompt-injection detector & quarantine
│   │   │   ├── evidence_verifier.py  # O(C+R) citation verifier & deterministic policy gates
│   │   │   ├── security.py           # Strict CSP, rate limiter, ES256 Cloud IAP JWT & Model Armor REST
│   │   │   ├── gcp_clients.py        # Lazy thread-safe BigQuery, Vertex AI, Firestore & Workflows pool
│   │   │   ├── stage_emitter.py      # Async SSE telemetry emitter for parallel DAG visualization
│   │   │   ├── config.py             # Runtime settings, model catalog & judge != synthesis guard
│   │   │   ├── pricing.py            # Per-query & Tier-1/Tier-2 Monthly TCO/ROI calculator
│   │   │   └── attribution.py        # Resource naming & GCP FinOps label helpers
│   │   ├── engines/
│   │   │   ├── adk_war_room.py       # Google ADK 2.15 ParallelAgent 3-way fan-out + ReviewAndCritiqueAgent
│   │   │   ├── serial_baseline.py    # Single-Agent Serial Baseline for /compare benchmarking
│   │   │   ├── safe_bq_runner.py     # Parameterized read-only BigQuery telemetry runner (100 MiB cap)
│   │   │   ├── mcp_registry.py       # SSRF-hardened MCP tool registry & Tier-1 sandbox adapters
│   │   │   ├── workflows_executor.py # Two-click approval ledger & live Cloud Workflows saga executor
│   │   │   └── replay.py             # Zero-credential Replay recorder, scrubber & SSE fixture player
│   │   ├── evaluation/
│   │   │   ├── judge.py              # Vertex AI GenAI Eval (:evaluateInstances), Claude Opus 5.5 & Gemini judges
│   │   │   └── leaderboard.py        # Deterministic recording aggregator (zero hardcoded benchmarks)
│   │   ├── ingestion/
│   │   │   ├── upload_validator.py   # Strict extension, size, traversal & binary log validator
│   │   │   ├── dlp_guard.py          # Cloud DLP PII redaction + offline deterministic preview
│   │   │   └── log_ingestor.py       # JSONL/CSV/log parser, prompt-injection scan & labeled BQ load
│   │   └── packs/loader.py           # Declarative pack.yaml loader with SHA-256 MANIFEST check
│   └── tests/                        # 46 offline tests (FSM, sanitizer, ADK, MCP SSRF, API, DLP, Eval, Replay, IaC)
├── frontend/
│   ├── src/
│   │   ├── pages/                    # WarRoomPage, ComparePage, IngestPage, BenchmarkPage, ReleasesPage
│   │   ├── components/               # Shell, AgentDAGCanvas, CitedBrief, EvidenceInspector, RemediationPanel, StageRail
│   │   ├── api/client.ts             # Typed REST & SSE client
│   │   ├── styles/{tokens,app}.css   # Warm Modern Bohemian Light/Dark tokens (zero inline styles)
│   │   └── utils/format.ts           # Citation parser & formula-safe CSV exporter
│   └── tests/frontend.test.ts        # 6 unit & strict CSP/security static verification suites
├── packs/
│   ├── mcp_registry.yaml             # Declarative Tier-1 sandbox & Tier-2 external MCP contracts
│   ├── secops_siem_triage/           # pack.yaml + corpus/{incidents,telemetry,intel,runbooks,MANIFEST}.json
│   ├── supply_chain_o2c_saga/        # pack.yaml + corpus/{incidents,telemetry,intel,runbooks,MANIFEST}.json
│   └── sre_outage_commander/         # pack.yaml + corpus/{incidents,telemetry,intel,runbooks,MANIFEST}.json
├── data/
│   ├── recordings/                   # 60 live-recorded, identifier-scrubbed Replay fixtures (Gemini 4 + 2.5)
│   └── releases.json                 # Release notes metadata
├── docs/images/                      # README walkthrough screenshots (excluded from container builds)
├── infra/
│   ├── sql/bigquery_schema.sql       # Partitioned & clustered BigQuery DDL (5 tables)
│   ├── workflows/                    # Atomic Cloud Workflows YAML sagas (O2C, SecOps, SRE)
│   └── terraform/                    # Modular Tier-1 Serverless & Tier-2 Enterprise Terraform IaC
└── scripts/
    ├── deploy.sh                     # Turnkey Cloud Run, Workflows, Firestore, BigQuery & Model Armor deployer
    ├── teardown.sh                   # Safe cleanup (--purge-data optional)
    ├── inventory_resources.sh        # One-command Cloud Asset Inventory + Model Armor discovery/audit
    ├── fetch_public_datasets.py      # Reproducible live public dataset curator
    ├── seed_data.py                  # Idempotent BigQuery dataset/table seeder
    ├── provision_model_armor.py      # Dedicated $0/mo Model Armor guardrail provisioner
    └── record_live_benchmarks.py     # Live benchmark runner & zero-credential Replay fixture recorder
```

---

## API Reference

| Method & Path | Purpose |
| :--- | :--- |
| `GET /health` | Container liveness, active mode (`replay` / `live`), and pack readiness. |
| `GET /api/v1/meta` | Returns available engines, synthesis/judge catalog, and guardrail status. |
| `GET /api/v1/packs` | Lists all 3 industry packs, specialists, manual baselines, and `15` scenarios. |
| `GET /api/v1/packs/{pack_id}/incidents/{incident_id}` | Returns full incident telemetry, correlated public intel, runbooks, and remediation diffs. |
| `GET /api/v1/mcp/registry` & `POST /api/v1/mcp/validate-url` | Inspects Tier-1/Tier-2 MCP contracts and tests external HTTPS URLs against SSRF guardrails. |
| `POST /api/v1/investigate/stream` | Streams SSE stages, live Parallel Agent DAG nodes, verified brief, citations, and optional independent judge scores. |
| `POST /api/v1/compare/stream` | Runs **Single-Agent Serial** vs. **ADK Parallel Multi-Agent War Room** side by side over SSE. |
| `POST /api/v1/remediate/preview` | Step 1: Returns dry-run diff, SHA-256 `plan_sha256`, and deterministic benign/margin-floor audit. |
| `POST /api/v1/remediate/approve` | Step 2a: Records mandatory two-click lead approval and returns an immutable `approval_token`. |
| `POST /api/v1/remediate/execute` | Step 2b: Fail-closed Cloud Workflows atomic saga execution (supports `dry_run` & simulated Step-2 auto-rollback). |
| `POST /api/v1/ingest/upload` | Validates uploaded JSONL/CSV/log files, runs Cloud DLP PII redaction & prompt-injection detection, and optionally loads into BigQuery. |
| `GET /api/v1/benchmarks/summary` & `POST /api/v1/tco/estimate` | Aggregates recorded evaluation benchmarks and models Tier-1 vs. Tier-2 Monthly GCP TCO & ROI. |
| `GET /api/v1/releases` | Returns structured release notes for the in-app Releases tab. |

---

## Quickstart (Local Verification)

```bash
cd solutions/ops-war-room

# 1. Create an isolated Python virtual environment and install dependencies
uv venv .venv --python python3
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 2. (Optional) Refresh curated public datasets from live CISA/MITRE/NWS/UN-LOCODE/GCP feeds
.venv/bin/python scripts/fetch_public_datasets.py

# 3. Run the offline backend & frontend verification suites and build the SPA
PYTHONPATH=backend .venv/bin/pytest backend/tests -v
cd frontend && npm install --no-package-lock && npm test && npm run build && cd ..

# 4. Launch the War Room Command Console locally (zero-credential Replay mode)
DEMO_MODE=replay PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

---

## Deploying to Google Cloud (< 15 Minutes)

### Option A: Turnkey Script Deployment (Tier-1 Serverless + Optional Public Replay)

```bash
cd solutions/ops-war-room
cp deploy/cloudrun.env.example deploy/cloudrun.env   # Set GCP_PROJECT_ID & IAP_MEMBERS
./scripts/deploy.sh --dry-run                        # Preview APIs, IAM, Workflows & Cloud Run plan
./scripts/deploy.sh --yes                            # Build, seed BigQuery, provision Firestore/Workflows/Model Armor & deploy
```

### Option B: Modular Terraform IaC (`infra/terraform/`)

```bash
cd solutions/ops-war-room/infra/terraform
cp terraform.tfvars.example terraform.tfvars         # Set project_id, container_image & iap_members
terraform init
terraform plan                                       # Set enable_enterprise_scale=true for Tier-2 warm Cloud Run & connectors
terraform apply
```

### Discovery & Clean Teardown

```bash
GCP_PROJECT_ID=your-gcp-project-id ./scripts/inventory_resources.sh
./scripts/teardown.sh --dry-run                      # Preview resource deletion
./scripts/teardown.sh --yes                          # Delete Cloud Run, Workflows, Artifact Repo & SAs (--purge-data for BQ/Firestore)
```
