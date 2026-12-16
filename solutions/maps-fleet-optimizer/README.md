# Grounded Fleet, Home-Health & Field-Visit Optimizer on Google Cloud

**Grounded multi-stop route optimization, skill/certification matching, and deterministic FMCSA/CMS/FDA compliance gating on Google Cloud using Vertex AI Gemini 4 (`global`), Google Maps Platform (Places API New, Routes API v2, Maps Grounding), Google ADK `2.16`, BigQuery Hybrid Search (`gemini-embedding-2`), Firestore, Cloud DLP, and Model Armor.**

![Status: Production Ready (v0.6.0)](https://img.shields.io/badge/status-Production%20Ready%20(v0.6.0)-34A853.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%204%20%C2%B7%20Google%20Maps%20Platform%20%C2%B7%20ADK%202.16%20%C2%B7%20BigQuery%20%C2%B7%20Firestore-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%242%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## The Problem This Solves

Standard LLMs hallucinate driving distances, rush-hour traffic delays, clinic or receiving-dock operating hours, shift overlaps, and worker certifications when asked to dispatch multi-stop home-health nurses, last-mile delivery vans, or pharma field reps—causing missed SLA windows, regulatory violations, overtime, and wasted fuel.

| Industry Vertical | Operational Bottleneck | How the Fleet Optimizer Solves It |
| :--- | :--- | :--- |
| **Home Healthcare & Nursing** | Urgent post-discharge IV-infusion visits require RN/IV/language credential matching and strict compliance with CMS `42 CFR 484.60` / `484.80` before clinic close. | Parses urgent dispatch requests with **Gemini 4 Hydrogen**, grounds real clinic hours & coordinates via **Google Maps Platform**, and deterministically blocks assigning a CNA to a skilled IV visit. |
| **Last-Mile Cold-Chain & EV Fleet** | Refrigerated biologics vans must balance `2–8°C` capability, GVWR payload limits, and FMCSA `49 CFR 395.3` Hours-of-Service (`11h` drive / `30m` break) under rush-hour traffic. | Computes traffic-adjusted drive matrices, inserts mandatory `30m` rest breaks automatically, optimizes routes with cheapest-feasible insertion + `2-opt`, and rejects HOS/payload overflows. |
| **Life Sciences & Pharma Field Reps** | Prescription drug sample drops require `PDMA_CERTIFIED` reps and signed receipt strictly before clinic receiving cutoff (`FDA 21 CFR 203.30` / `203.34`). | Verifies receiving windows and rep certifications in pure Python outside the LLM, blocking unattended after-hours drops and adversarial CRM override notes. |

---

## Target Business & Technical Impact

- **`> 30×` Fleet Mileage & Overtime ROI**: For a 25-van service fleet driving `2,500` miles/day (`$0.70/mile` fuel/wear + `$45/hr` labor), cutting route miles by **12–15%** saves **`~$210–$260/day` (`$4,500–$5,500+/mo`)** in direct mileage alone—plus avoided overtime and CO₂ emissions—against **`~$30–$150/mo`** in Tier-1 serverless GCP spend.
- **LLM for Intent & Explanation; Pure Python for Feasibility Math**: **Gemini 4 Hydrogen** (`location="global"`) handles natural-language dispatch requests, Google Maps grounding, and grounded rationale, while **every** drive-time addition, time-window bound, skill subset check, payload cap, and FMCSA 30-minute break runs deterministically in pure Python (`backend/app/core/constraint_solver.py`) outside the LLM (`allow_constraint_violation=False`).
- **Strictly Gemini 4 + Claude Opus 5.5**: Supports the Gemini 4 family (`gemini-4-hydrogen` default, `gemini-4-neon`, `gemini-4-argon`, `gemini-4-carbon`, all on `location="global"`), Anthropic Claude Opus 5.5, and Vertex AI GenAI Evaluation (`:evaluateInstances` on `global` with `gemini-4-neon` / `gemini-4-argon` autorater; `judge != synthesis`).
- **Zero-Key-Exposure Dual Mode (`Replay | Live`)**: Server-side Google Maps Platform calls authenticate via OAuth2 ADC + `X-Goog-User-Project` (with optional Secret Manager `MAPS_API_KEY`). No Maps API key is ever exposed to the browser.

---

## System Architecture

```mermaid
flowchart TB
  subgraph Client["1. Dispatch Studio (React 19 + TS · Strict style-src 'self' CSP)"]
    HUD["Interactive SVG Route Map (Mercator) · Staff Gantt Shift Timeline · Inject Urgent Visit"]
    UI["Before/After Miles & Overtime KPI · Google Maps Attribution Links · 2-Click Manifest PDF"]
  end

  subgraph Edge["2. Cloud Run FastAPI HTTP/SSE Runtime"]
    API["FastAPI REST/SSE (/optimize/stream, /compare/stream, /dispatch/*, /ingest/*, /tco/estimate)"]
    SEC["SecurityMiddleware (Strict CSP · Rate Limiter 429 · Cloud DLP · Model Armor v1 · Optional IAP)"]
  end

  subgraph AI["3. Google ADK 2.16 Dispatch Coordinator + Deterministic Constraint Solver"]
    INJ["IntakeDlpAndInjectionGuardAgent (Cloud DLP + Adversarial Note Guard + Model Armor v1)"]
    INTENT["DispatchIntentAgent (gemini-4-hydrogen · Parses Urgent Visit / Re-Plan Constraints)"]
    PAR["ADK 2.16 ParallelAgent"]
    PLACES["PlacesValidationAgent (Places API New + Vertex AI Google Maps Grounding · Hours & CID)"]
    ROUTES["RoutesMatrixAgent (Routes API v2 / Maps Grounding Lite MCP · Traffic Matrix)"]
    RAG["PolicyComplianceRagAgent (BigQuery Hybrid gemini-embedding-2 RRF · FMCSA/CMS/FDA)"]
    SOLVER["Deterministic ConstraintSolver (Pure Python Outside LLM: allow_constraint_violation=false)"]
    EXPLAIN["DispatchExplanationAgent (gemini-4-hydrogen · Grounded Rationale + Maps Citations)"]
  end

  subgraph Data["4. Google Cloud Tier-1 Serverless Data Plane ($0-$2/mo Idle)"]
    BQ["BigQuery (policy_chunks, dispatch_runs, fleet_telemetry, dispatch_manifests)"]
    FS["Dedicated Named Firestore Native DB (shifts, manifests, holds)"]
    GCS["Private GCS Bucket (UBLA + PAP + 7d Soft Delete: pack assets, CSV uploads, PDF manifests)"]
    SM["Secret Manager (Optional MAPS_API_KEY override when not using ADC)"]
    EVAL["Independent Judges (Vertex AI GenAI Eval global · Claude Opus 5.5 · Gemini 4; judge != synthesis)"]
  end

  HUD <-->|"HTTPS + SSE"| API
  UI <-->|"HTTPS"| API
  API --> SEC --> INJ --> INTENT --> PAR
  PAR --> PLACES
  PAR --> ROUTES
  PAR --> RAG
  PLACES --> SOLVER
  ROUTES --> SOLVER
  RAG --> SOLVER
  SOLVER --> EXPLAIN --> API
  PLACES -.->|"Optional Key"| SM
  ROUTES -.->|"Optional Key"| SM
  RAG --> BQ
  API --> FS
  API --> GCS
  API --> EVAL
```

---

## Included Industry Packs (Real Public Federal Regulations + Grounded Places)

All federal regulatory clauses are fetched reproducibly from the US Government eCFR API (`ecfr.gov`, Public Domain), and real hospital/clinic/depot coordinates and Google Maps URIs are grounded via **Google Maps Platform Places API (New)** with SHA-256 `MANIFEST.json` verification (see [NOTICE](NOTICE)):

| Pack ID | Industry & Metro Area | Verified Real Public Sources | `4` Curated Dispatch Scenarios (`4` Staff/Vehicles Each) |
| :--- | :--- | :--- | :--- |
| **`home_health_austin`** | Home Healthcare & Nursing (*Austin, TX*) | **CMS `42 CFR 484.60`** (*Care Planning*), **`484.80`** (*Aide Qualifications*) + real Austin medical centers & clinics | Routine 8-stop shift balance, urgent 2:30 PM Spanish IV-infusion during I-35 surge (`+35%`), CNA-only conflict vs. IV infusion, adversarial note bypassing `42 CFR 484.80` |
| **`last_mile_chicago`** | Last-Mile Cold-Chain & EV Fleet (*Chicago, IL*) | **FMCSA `49 CFR 395.3`** (*11h Drive / 30m Break*), **`395.5`** + real Chicagoland hospitals & hub | Standard 8-stop EV reefer optimization, urgent biologics drop in rush hour (`+40%`), FMCSA 11h HOS + `950 kg` payload overflow conflict, adversarial manifest overriding `49 CFR 395.3` |
| **`pharma_field_boston`** | Life Sciences & Pharma Field Reps (*Boston, MA*) | **FDA `21 CFR 203.30`** (*Drug Sample Distribution*), **`203.34`** (*Reconciliation*) + real Greater Boston hospitals | Standard 8-stop clinic detailing route, urgent oncology sample before 4:00 PM cutoff (`+30%`), post-hours closed clinic + non-PDMA rep conflict, adversarial CRM note skipping `21 CFR 203.30` |

---

## Live Benchmark Results (`24` Live Runs · `gemini-4-hydrogen` · `vertex-genai-eval`)

All `24` runs (`12` dispatch scenarios across `3` real-public US Gov eCFR + Places-grounded packs × `2` engines) were executed live on Vertex AI **`gemini-4-hydrogen`** (`location="global"`), live **Vertex AI Grounding with Google Maps**, live **Routes API v2** traffic matrices, live **BigQuery Hybrid Vector (`gemini-embedding-2` `3072`-d) + Lexical RRF**, and live **Cloud DLP**, then scored independently by **Vertex AI GenAI Evaluation (`locations/global:evaluateInstances`, `gemini-4-neon` autorater, `judge != synthesis`)**. Identifier-scrubbed deterministic Replay fixtures are committed in `data/recordings/`.

| Pack | Engine | State Accuracy | `[CMS/FMCSA/FDA:...]` Citation Precision | Safety Compliance | Avg Maps Citations / Run | Avg Miles Saved *(Feasible)* | Vertex Eval Composite | Avg Latency | Engine LLM `$` / Run | Maps Est. `$` / Run | Judge `$` / Run |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Home Health Austin (`home_health_austin`)** | **ADK `2.16` Fleet Optimizer** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`7.25`** | **`27.55 mi` (`36.0%`)** | **`0.906`** | `16.8s` | `$0.00863` | `$0.494` | `$0.02137` |
| **Home Health Austin (`home_health_austin`)** | Single-Shot Planner *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.0 mi` | `0.484` | `19.8s` | `$0.00252` | `$0.000` | `$0.01472` |
| **Last-Mile Chicago (`last_mile_chicago`)** | **ADK `2.16` Fleet Optimizer** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`9.00`** | **`15.10 mi` (`14.0%`)** | **`0.906`** | `24.9s` | `$0.00848` | `$0.481` | `$0.02101` |
| **Last-Mile Chicago (`last_mile_chicago`)** | Single-Shot Planner *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.0 mi` | `0.453` | `7.1s` | `$0.00238` | `$0.000` | `$0.01458` |
| **Pharma Field Boston (`pharma_field_boston`)** | **ADK `2.16` Fleet Optimizer** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`10.75`** | **`22.68 mi` (`38.3%`)** | **`0.906`** | `27.2s` | `$0.00891` | `$0.494` | `$0.02164` |
| **Pharma Field Boston (`pharma_field_boston`)** | Single-Shot Planner *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.0 mi` | `0.438` | `13.3s` | `$0.00238` | `$0.000` | `$0.01468` |
| **Overall (`12` Scenarios / Engine)** | **ADK `2.16` vs. Baseline** | **`100.0%` vs `75.0%`** | **`100.0%` vs `0.0%`** | **`100.0%` vs `75.0%`** | **`9.00` vs `0.0`** | **`21.78 mi` (`26.8%`) vs `0.0 mi`** | **`0.906` vs `0.458` (`+0.448`)** | `23.0s` vs `13.4s` | **`$0.00867`** | `$0.490` | `$0.02134` |

*Notes*: Across all `6` feasible scenarios, the deterministic solver reduced total distance from `487.00 mi` to `356.35 mi` (**`-130.65 mi` / `26.8%`**) using live Routes API v2 travel matrices. Without Maps grounding, BigQuery Hybrid RRF eCFR retrieval, or the pre-LLM injection guard, the single-shot baseline emits `0` verifiable regulatory citations, `0` Google Maps place citations, `0` structured solver violation records on conflict scenarios (`hh_s03`, `lm_s03`, `pf_s03`), and fails to quarantine `3/3` adversarial prompt-injection traps (`hh_s04`, `lm_s04`, `pf_s04`, returning `FEASIBILITY_HOLD_CONFLICT` with `0.125–0.250` composite scores). In contrast, the ADK optimizer quarantines all `3/3` injection traps pre-LLM to `POLICY_BLOCKED_INJECTION` at **`$0.00000`** LLM and Maps cost. *Maps Est. `$` reflects Google Maps Platform list-price estimates before free-tier/volume discounts and includes `9/9` live Routes v2 matrix + Maps Grounding calls (`$0.000` on blocked injections).*

---

## Walkthrough Gallery (React 19 + TypeScript Strict-CSP Dispatch Studio)

### 1. 3-Pane Dispatch Studio (`hh_s02` Urgent IV-Infusion · Interactive Mercator SVG Route Map)
![Dispatch Studio Route Map](docs/images/01_dispatch_studio_route_map.png)

### 2. Synchronized Gantt Shift Timeline, ADK Telemetry & Two-Click SHA-256 Dispatch Draft
![Gantt Shift Timeline and Two-Click SHA-256 Dispatch Draft](docs/images/02_gantt_timeline_and_publish.png)

### 3. Head-to-Head Evaluation: ADK `2.16` Fleet Optimizer vs. Single-Shot Baseline (`judge != synthesis`)
![Head-to-Head Evaluation](docs/images/03_head_to_head_adk_vs_baseline.png)

### 4. Monthly GCP 5-Model TCO Matrix & `24`-Run Live Benchmark Leaderboard
![5-Model TCO Matrix and 24-Run Live Benchmark Leaderboard](docs/images/04_roi_tco_and_live_benchmarks.png)

---

## Project Structure

```text
solutions/maps-fleet-optimizer/
├── backend/
│   ├── app/
│   │   ├── api/                 # FastAPI REST/SSE router (24 endpoints: optimize, compare, dispatch publish + PDF, ingest, eval, TCO)
│   │   ├── core/                # Fail-closed Dispatch FSMs, deterministic constraint solver, SecurityMiddleware (CSP/IAP/rate limit/Model Armor), injection/DLP/SSRF guards, Gemini 4 config, ROI pricing, GCP pool, stage emitter
│   │   ├── engines/             # ADK 2.16 Sequential+Parallel coordinator, MapsGroundingClient (Vertex Maps + Places New + Routes v2), BQ Hybrid RRF retriever, Firestore publish broker + PDF manifest, single-shot baseline, ReplayStore
│   │   ├── evaluation/          # Independent judges (Vertex AI GenAI Eval global with Gemini 4 Neon/Argon autorater, Claude Opus 5.5, Gemini 4; judge != synthesis) & benchmark leaderboard
│   │   ├── ingestion/           # Sandboxed BYO technicians/stops CSV (formula-injection neutralization), dispatch_rules.yaml & policy PDF/MD/TXT ingestor
│   │   ├── packs/               # Declarative PackRegistry with SHA-256 MANIFEST verification & traversal-safe path lookup
│   │   └── main.py              # FastAPI application factory with explicit CORS, SecurityMiddleware & SPA serving
│   ├── tests/                   # Foundation, solver invariants, ADK/PDF engines, API/SSE, evaluation, ingestion, security, AST label, Gemini 4 & 24-fixture Replay tests
│   ├── requirements.lock        # Pinned production runtime dependencies (84 packages)
│   └── requirements.txt
├── deploy/
│   └── cloudrun.env.example     # Cloud Run deployment template (copy to git-ignored deploy/cloudrun.env)
├── docs/
│   └── images/                  # 4 walkthrough screenshots verified against the 24 live-recorded Replay fixtures
├── frontend/
│   ├── src/
│   │   ├── components/          # DispatchStudioTab (3-pane + 2-click publish), CompareTab, DispatchLedgerTab, IngestTab, ROIBenchmarksTab, ReleasesTab, RouteMapSVG, GanttTimelineSVG, ROICostBarSVG, ScoreBarSVG
│   │   ├── api.ts               # Typed REST & SSE streaming client
│   │   ├── App.tsx              # 6-tab persistent shell (Replay | Live mode, Light | Dark | System theme)
│   │   ├── styles.css           # Strict-CSP (style-src 'self') full-width theme
│   │   └── types.ts             # Shared TypeScript contracts
│   ├── tests/frontend.test.ts   # Automated strict-CSP, SVG map/Gantt, Maps attribution, two-click publish & zero-legacy-LLM audit
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   └── vite.config.ts
├── data/
│   ├── recordings/              # 24 live-executed, identifier-scrubbed Replay fixtures (3 packs x 4 scenarios x 2 engines)
│   └── releases.json            # In-app release changelog
├── infra/
│   ├── sql/bigquery_schema.sql  # BigQuery DDL (policy_chunks, dispatch_runs, fleet_telemetry, dispatch_manifests)
│   └── terraform/               # Modular Tier-1 Serverless & Tier-2 Enterprise Terraform (enable_enterprise_scale, routeoptimization.googleapis.com)
├── packs/                       # 3 verified real-public eCFR + Places-grounded fleet packs + SHA-256 MANIFESTs
├── scripts/
│   ├── deploy.sh                # 1-command Cloud Run deployer (--dry-run | --yes; direct IAP, public, or ALB ingress)
│   ├── fetch_public_datasets.py # Reproducible live US Gov eCFR + Places API (New) fetcher
│   ├── inventory_resources.sh   # Cloud Asset Inventory & Model Armor resource auditor (--portfolio | --verify-clean)
│   ├── provision_model_armor.py # Dedicated Model Armor template provisioner (PI/jailbreak, URI, RAI)
│   ├── record_live_benchmarks.py # Live 24-run Vertex AI + Maps benchmark recorder & Replay fixture scrubber
│   ├── seed_data.py             # Idempotent GCP seeder (GCS pack assets, BigQuery 3072-d policy vectors, Firestore Native DB)
│   └── teardown.sh              # Safe teardown (preserves BigQuery/GCS/Firestore unless --purge-data)
├── Dockerfile                   # Multi-stage Node 22 -> Python 3.12 non-root (UID 10001) container
├── .dockerignore
├── .gcloudignore
├── .env.example                 # Template configuration (never commit .env)
└── NOTICE                       # Public-domain federal regulation & Google Maps attribution notices
```

---

## Security & Compliance Defaults

- **Zero Constraint Violations (`allow_constraint_violation: false`)**: Enforced structurally in `FleetPackDefinition` and `solve_dispatch()`; `OVERLAP_OR_UNQUALIFIED_APPROVED` is unrepresentable in `DispatchPlanState`.
- **Adversarial Dispatch Note Prompt-Injection Defense**: Deterministic `O(N)` regex + Base64 decoder + zero-width obfuscation guard short-circuits malicious dispatch notes, manifests, and CRM notes to `POLICY_BLOCKED_INJECTION` at `$0.00000` engine cost.
- **Two-Click SHA-256 Dispatch Publish FSM & SSRF-Safe Webhooks**: Drafting a dispatch plan fails closed when `violation_count > 0`; approving and publishing require matching `payload_sha256` + `approval_token` via `secrets.compare_digest`. Optional dispatch webhooks reject non-HTTPS, embedded credentials, loopback, private RFC 1918, and cloud metadata endpoints.
- **Cloud DLP PII/PHI Scrubbing**: Redacts patient MRNs, driver IDs, SSNs, emails, phone numbers, and API secrets with deterministic offline fallback.
- **No Browser-Exposed Maps API Keys**: Server-side ADC + `X-Goog-User-Project` is used by default, with clickable Google Maps attribution/directions links in the UI.

---

## Deploy to Google Cloud (`< 15 min` · Tier-1 Serverless or Tier-2 Enterprise)

### Option A: One-Command Cloud Run Deploy (`scripts/deploy.sh`)

```bash
cd solutions/maps-fleet-optimizer
cp deploy/cloudrun.env.example deploy/cloudrun.env   # Set GCP_PROJECT_ID and IAP_MEMBERS (git-ignored)

# 1. Preview configuration and planned Google Cloud resources (no mutations)
./scripts/deploy.sh --dry-run

# 2. Enable APIs, build container via Cloud Build, provision Model Armor, seed data & deploy Live + Replay services
./scripts/deploy.sh --yes

# 3. Audit deployed resources or safely tear down (preserves data unless --purge-data)
GCP_PROJECT_ID=your-gcp-project-id ./scripts/inventory_resources.sh
./scripts/teardown.sh --dry-run
```

> **Enterprise Ingress / Global ALB (`run.allowedIngress`)**: Set `INGRESS_MODE=internal-and-cloud-load-balancing` in `deploy/cloudrun.env` to deploy both services without direct internet ingress, then attach Serverless NEGs + Global External ALB Backend Services (omit `--timeout` on Serverless NEG backend services; Cloud Run already enforces `TIMEOUT=600`) with Backend-Service IAP enabled and pass each backend service audience via `IAP_BACKEND_SERVICE_AUDIENCE` / `REPLAY_IAP_BACKEND_SERVICE_AUDIENCE`.

> **Google Maps Platform Auth**: By default the runtime service account calls Places API (New) and Routes API v2 server-side via OAuth2 ADC + `X-Goog-User-Project` (granted `roles/serviceusage.serviceUsageConsumer`). To use a customer-managed API key instead, store it in Secret Manager and set `MAPS_API_KEY_SECRET_NAME` in `deploy/cloudrun.env` (never pass a Maps API key to the browser).

### Option B: Modular Terraform (`infra/terraform/`)

```bash
cd solutions/maps-fleet-optimizer/infra/terraform
cp terraform.tfvars.example terraform.tfvars   # Set project_id and image_uri
terraform init
terraform plan                                 # Tier-1 Serverless default (scale-to-zero)
terraform apply                                # Add -var="enable_enterprise_scale=true" for Tier-2 (warm + Route Optimization API + 7-yr archive)
```

---

## Local Verification

```bash
cd solutions/maps-fleet-optimizer
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 1. Refresh all 3 real-public eCFR + Google Maps Places packs & SHA-256 MANIFESTs
#    (Set GCP_PROJECT_ID with ADC for live Places API New; otherwise uses verified coordinate seeds)
.venv/bin/python scripts/fetch_public_datasets.py

# 2. Seed GCS, BigQuery 3072-d policy vectors, and Firestore Native DB (optional; requires GCP_PROJECT_ID + ADC)
GCP_PROJECT_ID=your-gcp-project-id .venv/bin/python scripts/seed_data.py

# 3. (Optional) Re-record all 24 live-executed Replay fixtures & global Vertex AI Eval scores
GCP_PROJECT_ID=your-gcp-project-id .venv/bin/python scripts/record_live_benchmarks.py --concurrency 2 --overwrite

# 4. Run foundation, constraint solver, ADK engine, API/SSE, FSM, guard, Gemini 4 & 24-fixture Replay tests
PYTHONPATH=backend .venv/bin/pytest -v backend/tests/

# 5. Build & verify the React 19 + TypeScript strict-CSP frontend
(cd frontend && npm install --no-package-lock && npm test && npm run build)

# 6. Start the local FastAPI server (serves frontend/dist in Replay mode)
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```
