# Grounded Fleet, Home-Health & Field-Visit Optimizer on Google Cloud

**Grounded multi-stop route optimization, skill/certification matching, and deterministic FMCSA/CMS/FDA compliance gating on Google Cloud using Vertex AI Gemini 4 (`global`), Google Maps Platform (Places API New, Routes API v2, Maps Grounding), Google ADK `2.16`, BigQuery Hybrid Search (`gemini-embedding-2`), Firestore, Cloud DLP, and Model Armor.**

![Status: In Progress (v0.4.0)](https://img.shields.io/badge/status-In%20Progress%20(v0.4.0)-FBBC04.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%204%20%C2%B7%20Google%20Maps%20Platform%20%C2%B7%20ADK%202.16%20%C2%B7%20BigQuery%20%C2%B7%20Firestore-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%242%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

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

## Project Structure (`v0.4.0`)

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
│   ├── tests/                   # Foundation, solver invariants, ADK/PDF engines, API/SSE, evaluation, ingestion, security, AST label & Gemini 4 policy tests
│   └── requirements.txt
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
│   └── releases.json            # In-app release changelog
├── infra/
│   └── sql/bigquery_schema.sql  # BigQuery DDL (policy_chunks, dispatch_runs, fleet_telemetry, dispatch_manifests)
├── packs/                       # 3 verified real-public eCFR + Places-grounded fleet packs + SHA-256 MANIFESTs
├── scripts/
│   ├── fetch_public_datasets.py # Reproducible live US Gov eCFR + Places API (New) fetcher
│   └── seed_data.py             # Idempotent GCP seeder (GCS pack assets, BigQuery 3072-d policy vectors, Firestore Native DB)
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

# 3. Run foundation, constraint solver, ADK engine, FSM, guard & Gemini 4 policy tests
PYTHONPATH=backend .venv/bin/pytest -v backend/tests/

# 4. Build & verify the React 19 + TypeScript strict-CSP frontend
(cd frontend && npm install --no-package-lock && npm test && npm run build)

# 5. Start the local FastAPI server (serves frontend/dist in Replay mode)
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```
