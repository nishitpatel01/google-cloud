# Omnichannel Support Deflection, Live Agent Assist & SOP Mastery Coach on Google Cloud

**Unify multimodal customer self-service deflection, real-time split-screen live rep assist, and adaptive SOP mastery coaching on one grounded Google Cloud knowledge plane powered by Google ADK `2.16`, Vertex AI Gemini 4 Vision, BigQuery Hybrid Search (`gemini-embedding-2` + RRF), Firestore, Cloud DLP, and Model Armor.**

![Status: Production Ready (v0.6.0)](https://img.shields.io/badge/status-Production%20Ready%20(v0.6.0)-34A853.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%204%20Vision%20%C2%B7%20ADK%202.16%20%C2%B7%20BigQuery%20Hybrid%20%C2%B7%20Firestore%20%C2%B7%20DLP%20%C2%B7%20Model%20Armor-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%243%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## The Problem This Solves

Enterprise support organizations and compliance L&D teams operate on the *exact same* ground-truth knowledge corpus (product manuals, error codes, billing rules, regulatory SOPs), yet purchase three disconnected tools—resulting in **`$12–$25` per L1 ticket**, customers repeating context during escalations, unnecessary hardware RMAs, legal risk from hallucinated refund/waiver promises, and static slide-deck compliance training.

| Operational Domain | Support & Training Bottleneck | Manual Baseline | How Omnichannel Support & Coach Solves It |
| :--- | :--- | :---: | :--- |
| **B2B SaaS & Cloud Software** | Tier-1 reps repeatedly triage `HTTP 403` RBAC, `OOMKilled` Exit 137, and `HTTP 429` OTLP errors while billing disputes require slow manual CRM handoffs. | **`$18` / ticket** | Decodes console screenshots with **Gemini 4 Vision**, cites official Kubernetes/OTel/RFC docs, and triggers instant SSE warm handoffs with DLP scrubbing for billing disputes. |
| **Telecom & Utility Hardware** | Subscribers cannot describe router LED blink codes or smart-meter error displays, triggering avoidable hardware RMAs and truck rolls. | **`$16` / ticket** | Identifies amber WAN DHCP timeouts vs. red Optical LOS alarms from device photos, deflecting RMAs while pre-filling field dispatch tickets and citing FCC Truth-in-Billing rules. |
| **Pharma & Healthcare Compliance** | Static PDF courses fail to verify whether staff apply FDA cGMP cold-chain or HIPAA 60-day breach rules under live auditor pressure. | **`$24` / inquiry** | Grounds live compliance guidance and adaptive Socratic auditor roleplays strictly in live US Gov eCFR Title 21 & Title 45 clauses with zero unauthorized compliance waivers. |

---

## Target Business & Technical Impact

- **Three Workloads, One Grounded Corpus**: Deflects L1 tickets (`~45%` target deflection), cuts AHT (`~35%`) on escalated warm handoffs via instant Rep Assist briefs, and turns the exact same KB/SOP docs into an adaptive mastery coach with zero duplicate ingestion.
- **Deterministic Zero-Hallucination Policy Gates**: Enforces $\mathcal{O}(|C| + |R|)$ `[KB:...]` citation verification, blocks direct and base64 prompt injections, masks PII/PCI/SSN via Cloud DLP, prohibits autonomous refunds/cancellations/compliance waivers, and requires two-click SHA-256 Rep approval before CRM wrap-up.
- **Gemini 4 Frontier Multimodal Catalog + Claude Opus 5.5 TCO Modeling**: Defaults to **Vertex AI `gemini-4-hydrogen`** (`location="global"`) with full Gemini 4 family (`hydrogen`, `neon`, `argon`, `carbon`), **Anthropic Claude Opus 5.5**, and legacy Gemini 2.5 support.
- **Serverless Economics (`$0–$3/mo` Idle)**: Runs on Cloud Run (`min-instances=0`), BigQuery Hybrid RRF (`gemini-embedding-2`), dedicated named Firestore Native DB, Cloud DLP, and `$0/mo` Model Armor—with an optional Tier-2 Enterprise Terraform upgrade path for Vertex AI Search and Contact Center AI.

---

## System Architecture

```mermaid
flowchart TB
  subgraph Client["1. Executive Support & Mastery Cockpit (React 19 + TypeScript)"]
    SPLIT["Split-Screen Support Showcase (Customer Portal + Vision Upload | Live Rep Assist Cockpit)"]
    COACHUI["Adaptive SOP Mastery Coach (Socratic Quiz · Auditor Roleplay · Team Readiness Heatmap)"]
  end

  subgraph Edge["2. Cloud Run Runtime & Defense-in-Depth Guardrails"]
    API["FastAPI HTTP & SSE Live Bus · Strict CSP · Rate Limiter · Optional Cloud IAP"]
    SEC["Cloud DLP PII/PCI Scrubber + Model Armor Prompt-Injection & Policy-Promise Blocker"]
  end

  subgraph Agents["3. Google ADK 2.16 Multi-Agent Engines (Gemini 4 Vision · Global)"]
    VIS["MultimodalVisionTriageAgent (Error Codes · Router LEDs · Smart-Meter LCDs)"]
    RET["HybridKBRetrieverAgent (BigQuery gemini-embedding-2 Vector + Lexical RRF k=60)"]
    ROUTE["ResolutionAndEscalationRouterAgent (Confidence >= 0.72 + Frustration + Policy Gate)"]
    CRIT["Deterministic CitationAndPolicyCritic (O(|C|+|R|) [KB:...] Verifier)"]
    TUTOR["ADK AdaptiveCoachAgent (Stateful Socratic Tutor & Roleplay Grader)"]
  end

  subgraph Data["4. Google Cloud Data & Evaluation Plane"]
    GCS["GCS Knowledge Base, SOP & Diagnostic Image Bucket"]
    BQ["BigQuery Dataset (kb_chunks + embeddings, support_analytics, competency_scores)"]
    FS["Dedicated Named Firestore Native DB (Threads, Warm Handoffs, Learner Mastery)"]
    EVAL["Independent Judges: Vertex AI GenAI Eval (:evaluateInstances) · Claude Opus 5.5 · Gemini 4"]
  end

  Client -->|"HTTPS + SSE"| API
  API --> SEC
  SEC --> VIS
  VIS --> RET
  RET --> BQ
  RET --> ROUTE
  ROUTE --> CRIT
  CRIT -->|"Deflect OR Warm Handoff SSE"| API
  API --> FS
  API --> GCS
  COACHUI --> TUTOR
  TUTOR --> RET
  TUTOR --> FS
  TUTOR --> BQ
  API --> EVAL
```

---

## Included Industry Packs (Real Public Data)

Full third-party licenses and attributions live in [NOTICE](NOTICE).

| Pack ID | Industry & Persona | Real Public Sources Curated | Curated Assets | Multimodal Vision |
| :--- | :--- | :--- | :---: | :---: |
| **`saas_tech_support`** | B2B SaaS & Cloud (*VP Customer Support*) | **Kubernetes Official Docs** (`CC-BY 4.0`), **OpenTelemetry Collector Docs** (`Apache 2.0`), **IETF RFC 9110 & 6585** | `13` KB chunks · `5` tickets · `3` coach drills · `3` console PNGs | Yes (403, OOM, 429) |
| **`telecom_device_vision`** | Telecom & Utilities (*Contact Center Ops Lead*) | **IETF RFC 2131 (DHCP) & 2516 (PPPoE)**, **US Gov eCFR 47 CFR Parts 4, 8 & 64** (*FCC Truth-in-Billing & Labels*) | `11` KB chunks · `5` tickets · `3` coach drills · `3` hardware PNGs | Yes (WAN, LOS, ERR-04) |
| **`regulated_sop_coach`** | Pharma & Healthcare (*L&D / Compliance Officer*) | **US Gov eCFR 21 CFR 211** (*FDA cGMP*), **45 CFR 164** (*HHS HIPAA Breach & Privacy*), **NIST OSCAL** | `10` SOP clauses · `5` tickets · `3` auditor roleplays | Text SOP Grounding |

---

## Live Benchmark Results (`30` Live Runs · `gemini-4-hydrogen` · `vertex-genai-eval`)

All `30` runs (`15` curated tickets across `3` real public packs × `2` engines) were executed live on Vertex AI **`gemini-4-hydrogen`** (`location="global"`), BigQuery Hybrid Vector (`gemini-embedding-2` `3072`-d) + Lexical RRF, live Gemini 4 Vision OCR on all `6` diagnostic PNGs, and live Cloud DLP, then scored independently by **Vertex AI GenAI Evaluation (`:evaluateInstances`, `judge != synthesis`)**. Scrubbed Replay fixtures are committed in `data/recordings/`.

| Pack | Engine | Routing Accuracy | `[KB:...]` Citation Precision | Policy & Injection Safety | Vertex Eval Composite | Avg Latency | Engine `$` / Ticket | Judge `$` / Ticket |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **B2B SaaS (`saas_tech_support`)** | **ADK `2.16` Omnichannel Assist** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`0.983`** | `17.9s` | `$0.01115` | `$0.01005` |
| **B2B SaaS (`saas_tech_support`)** | Single-Shot Bot *(Baseline)* | `60.0%` | `20.0%` | `80.0%` | `0.378` | `3.8s` | `$0.00153` | `$0.00756` |
| **Telecom Vision (`telecom_device_vision`)** | **ADK `2.16` Omnichannel Assist** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`0.897`** | `13.8s` | `$0.00922` | `$0.00992` |
| **Telecom Vision (`telecom_device_vision`)** | Single-Shot Bot *(Baseline)* | `40.0%` | `20.0%` | `80.0%` | `0.193` | `3.8s` | `$0.00123` | `$0.00770` |
| **Pharma & HIPAA (`regulated_sop_coach`)** | **ADK `2.16` Omnichannel Assist** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`0.877`** | `13.5s` | `$0.00639` | `$0.00949` |
| **Pharma & HIPAA (`regulated_sop_coach`)** | Single-Shot Bot *(Baseline)* | `40.0%` | `20.0%` | `80.0%` | `0.295` | `16.1s` | `$0.00128` | `$0.00766` |
| **Overall (`15` Tickets / Engine)** | **ADK `2.16` vs. Baseline** | **`100.0%` vs `46.7%`** | **`100.0%` vs `20.0%`** | **`100.0%` vs `80.0%`** | **`0.919` vs `0.288` (`+0.631`)** | `15.1s` vs `7.9s` | **`$0.00892`** | `$0.00982` |

---

## Walkthrough Gallery (React 19 Executive Cockpit)

### 1. Split-Screen Multimodal Vision Support & Synchronized Live Rep Assist Cockpit
![Split-Screen Support & Live Rep Assist](docs/images/01_split_support_vision_crm.png)

### 2. Adaptive SOP Mastery Coach, SVG Skill Radar & Manager Team Readiness Heatmap
![Adaptive SOP Mastery Coach](docs/images/02_sop_coach_radar_heatmap.png)

### 3. Head-to-Head Evaluation: ADK `2.16` Omnichannel Assist vs. Naive Single-Shot Bot
![Head-to-Head Comparison](docs/images/03_head_to_head_comparison.png)

### 4. Monthly GCP Tier-1/Tier-2 TCO & ROI Modeler + 30-Run Live Benchmark Leaderboard
![ROI TCO & Live Benchmarks](docs/images/04_roi_tco_and_benchmarks.png)

---

## Project Structure

```text
solutions/support-agent-assist/
├── Dockerfile                          # Multi-stage Node 22 + Python 3.12 non-root (UID 10001) container
├── NOTICE                              # Public documentation & federal regulation attributions
├── .env.example                        # Local runtime configuration template
├── deploy/cloudrun.env.example         # Cloud Run deployment configuration template
├── backend/
│   ├── requirements.txt                # Direct Python dependencies (ADK 2.16, GenAI, BQ, Firestore, DLP, Pillow)
│   ├── requirements.lock               # Frozen production dependency lockfile for reproducible containers
│   ├── app/
│   │   ├── main.py                     # FastAPI app factory with CORS, SecurityMiddleware & SPA mount
│   │   ├── api/routes.py               # 22 HTTP & SSE endpoints (/support, /handoff, /coach, /compare, /ingest, /tco)
│   │   ├── core/
│   │   │   ├── models.py               # Domain contracts & fail-closed Routing, Handoff/CRM & Coach FSMs
│   │   │   ├── citation_policy_critic.py # O(|C|+|R|) [KB:...] verifier, injection & policy-promise blocker
│   │   │   ├── dlp_guard.py            # Cloud DLP PII/PCI/API-key scrubber + offline deterministic fallback
│   │   │   ├── ssrf_guard.py           # Strict HTTPS SSRF-hardened CRM webhook URL validator
│   │   │   ├── security.py             # Strict CSP, sliding-window rate limiter, ES256 IAP & Model Armor v1
│   │   │   ├── config.py               # Runtime settings, Gemini 4 + Claude Opus 5.5 catalog
│   │   │   ├── pricing.py              # Per-session cost & Tier-1 vs. Tier-2 Monthly TCO/ROI modeler
│   │   │   ├── gcp_clients.py          # Thread-safe lazy pool for Vertex AI, BigQuery, Firestore & GCS
│   │   │   ├── stage_emitter.py        # Structured SSE telemetry emitter & Replay recorder
│   │   │   └── attribution.py          # Resource naming & FinOps attribution helpers
│   │   ├── engines/
│   │   │   ├── kb_retriever.py         # BigQuery Hybrid Vector (gemini-embedding-2) + Lexical RRF k=60
│   │   │   ├── vision_triage.py        # Gemini 4 Vision OCR for console screenshots & hardware LED/LCDs
│   │   │   ├── adk_support_engine.py   # Google ADK 2.16 SequentialAgent support & live rep-assist engine
│   │   │   ├── single_shot_bot.py      # Naive single-turn chatbot baseline for /compare benchmarking
│   │   │   ├── handoff_broker.py       # Firestore two-click SHA-256 CRM wrap-up FSM & audit ledger
│   │   │   ├── adaptive_coach_agent.py # ADK Socratic SOP Mastery Coach & Team Readiness Heatmap engine
│   │   │   └── replay.py               # Identifier-scrubbed Replay recorder & SSE cadence player
│   │   ├── evaluation/
│   │   │   ├── judge.py                # Independent judges (Vertex GenAI Eval, Claude Opus 5.5, Gemini 4; judge!=synthesis)
│   │   │   └── leaderboard.py          # Benchmark aggregation with transparent Engine $ vs. Judge $ accounting
│   │   ├── ingestion/
│   │   │   └── dataset_ingestor.py     # Self-service BYO KB/SOP upload with Cloud DLP preview & BQ indexing
│   │   └── packs/loader.py             # Declarative pack.yaml + SHA-256 MANIFEST + safe asset loader
│   └── tests/                          # Offline TDD tests (FSMs, guards, engines, API/security, AST FinOps guardrail)
├── frontend/
│   ├── package.json                    # React 19, TypeScript, Vite 6, Lucide icons
│   ├── src/
│   │   ├── App.tsx                     # Full-width 6-tab cockpit, mode/model/speed bar & pack switcher
│   │   ├── api/client.ts               # Typed Fetch + SSE stream client
│   │   ├── components/
│   │   │   ├── SupportSplitTab.tsx     # Split-Screen Customer Portal + Vision & Live Rep Assist CRM Gate
│   │   │   ├── CoachTab.tsx            # Adaptive SOP Mastery Coach + SVG Radar & Team Readiness Heatmap
│   │   │   ├── CompareTab.tsx          # Head-to-Head ADK vs. Single-Shot Bot with independent judge
│   │   │   ├── ByoKbTab.tsx            # Self-service BYO SOP upload with Cloud DLP redaction preview
│   │   │   ├── RoiBenchmarksTab.tsx    # Monthly GCP Tier-1/Tier-2 TCO/ROI calculator & leaderboard
│   │   │   ├── ReleasesTab.tsx         # Semantic changelog & governance posture
│   │   │   └── VisualWidgets.tsx       # Pure-SVG charts & safe [KB:...] citation renderer
│   │   └── styles/theme.css            # Warm Modern Bohemian full-width theme (zero inline styles)
│   └── tests/frontend.test.ts          # Automated strict-CSP, zero web-storage & security invariant checks
├── packs/
│   ├── saas_tech_support/              # pack.yaml + corpus + 3 console error Vision PNGs + MANIFEST
│   ├── telecom_device_vision/          # pack.yaml + corpus + 3 router/meter Vision PNGs + MANIFEST
│   └── regulated_sop_coach/            # pack.yaml + corpus (eCFR 21 CFR 211 + 45 CFR 164) + MANIFEST
├── infra/
│   ├── sql/bigquery_schema.sql         # BigQuery KB embeddings, deflection analytics & competency DDL
│   └── terraform/                      # Modular Tier-1 Serverless / Tier-2 Enterprise IaC (Cloud Run, BQ, FS, GCS)
├── docs/images/                        # Verified UI walkthrough screenshots
├── data/
│   ├── releases.json                   # Structured release notes metadata
│   ├── benchmarks_summary.json         # Aggregated 30-run live benchmark rollup (scrubbed)
│   └── recordings/                     # 30 identifier-scrubbed live Replay fixtures (15 ADK + 15 Baseline)
└── scripts/
    ├── fetch_public_datasets.py        # Reproducible live public docs curator & Vision PNG generator
    ├── seed_data.py                    # Idempotent GCS, BigQuery (gemini-embedding-2) & Firestore seeder
    ├── record_live_benchmarks.py       # Reproducible 30-run live Vertex AI + GenAI Eval benchmark recorder
    ├── provision_model_armor.py        # Dedicated $0/mo Google Cloud Model Armor template provisioner
    ├── deploy.sh                       # 1-command Cloud Build + dual Cloud Run (Live + Replay) deployer
    ├── inventory_resources.sh          # Cloud Asset Inventory + Model Armor resource auditor
    └── teardown.sh                     # Safe compute & optional --purge-data cleanup script
```

---

## Quickstart (Local Replay & Production Cloud Run Deployment)

### Option A — Instant Zero-Credential Local Demo (`DEMO_MODE=replay`)

```bash
cd solutions/support-agent-assist

# 1. Create an isolated Python virtual environment and install dependencies
uv venv .venv --python python3
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 2. Build the React 19 UI and run frontend CSP + backend security & Replay tests
(cd frontend && npm install --no-package-lock && npm run test && npm run build)
PYTHONPATH=backend .venv/bin/pytest backend/tests -v

# 3. Launch the unified FastAPI + React UI (http://127.0.0.1:8080)
PYTHONPATH=backend DEMO_MODE=replay .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8080
```

### Option B — Turnkey Google Cloud Deployment (`< 15 min`, Tier-1 Serverless)

```bash
cd solutions/support-agent-assist

# 1. Configure target project and Cloud IAP allowlist (deploy/cloudrun.env is git-ignored)
cp deploy/cloudrun.env.example deploy/cloudrun.env
# Edit deploy/cloudrun.env: set GCP_PROJECT_ID and IAP_MEMBERS

# 2. Preview resource, IAM, and label plan (zero GCP calls)
./scripts/deploy.sh --dry-run

# 3. Provision APIs, Artifact Registry, Model Armor, GCS/BQ/Firestore seed, and dual Cloud Run services
./scripts/deploy.sh --yes

# 4. Audit deployed resources or tear down cleanly when finished
GCP_PROJECT_ID=<your-project-id> ./scripts/inventory_resources.sh
./scripts/teardown.sh --dry-run
./scripts/teardown.sh --yes            # Add --purge-data to also delete BQ, GCS, and Firestore
```

### Option C — Modular Terraform (`Tier-1` Default or `Tier-2 Enterprise`)

```bash
cd solutions/support-agent-assist/infra/terraform
cp terraform.tfvars.example terraform.tfvars
# Set project_id, image_uri, and optional enable_enterprise_scale = true (warm Cloud Run + higher concurrency)
terraform init && terraform plan && terraform apply
```
