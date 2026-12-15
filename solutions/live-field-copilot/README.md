# Live Field-Technician Visual Copilot & Safety Guardian on Google Cloud

**Hands-free multimodal field service guidance and deterministic OSHA/EPA hazard barge-in on Google Cloud using Vertex AI Gemini Live API (`gemini-live-2.5-flash-native-audio`), Google ADK `2.16` + Gemini 4 (`global`), BigQuery Hybrid Search (`gemini-embedding-2`), Firestore, Cloud DLP, and Model Armor.**

![Status: Production Ready (v0.6.0)](https://img.shields.io/badge/status-Production%20Ready%20(v0.6.0)-34A853.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%20Live%20API%20%C2%B7%20Gemini%204%20%C2%B7%20ADK%202.16%20%C2%B7%20BigQuery%20%C2%B7%20Firestore%20%C2%B7%20Model%20Armor-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%242%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## The Problem This Solves

Field technicians servicing 480V industrial switchgear, commercial R-410A chillers, and 5G telecom towers work hands-free in high-hazard spaces. Stopping to flip through 400-page OEM manuals drives expensive repeat truck rolls (`$450–$900` each) and exposes crews to missed Lockout/Tagout (LOTO), energized busbars, pressurized refrigerant venting, or unclipped fall-arrest hazards.

| Field Vertical | Operational Bottleneck | Repeat Dispatch Cost | How the Live Field Copilot Solves It |
| :--- | :--- | :---: | :--- |
| **Manufacturing & Data Centers** | 480V MCC switchgear maintenance requires strict OSHA `29 CFR 1910.147` LOTO, `0.0V` verification, and Class 0 PPE before accessing live busbars. | **`$750` / roll** | Monitors live `1 FPS` camera frames alongside hands-free voice; fires an immediate **STOP BARGE-IN** when an energized busbar, missing padlock, or bare hands appear and cites `29 CFR 1910.147` / `1910.333` & OEM torque specs. |
| **Commercial HVAC & Energy** | Opening R-410A chillers under pressure causes frostbite burns and EPA `40 CFR 82.156` refrigerant venting fines. | **`$580` / roll** | Reads manifold pressure gauges (`340 PSI` live vs. `0 psig / 10 in. Hg` vacuum), blocks venting violations, verifies cryogenic gloves + splash goggles, and retrieves flare torque specs hands-free. |
| **Telecom & Utilities Field Service** | 5G cell-site climbers face active `28 GHz` RF MPE beams, `-48V DC` shelves, and 115 ft fall-arrest tie-off compliance (`29 CFR 1910.268`). | **`$820` / roll** | Continuously flags live RF MPE alarms (`> 100% MPE`) and unclipped harness lanyards with clickable SVG hazard bounding boxes and enforces two-click SHA-256 EHS sign-off before closing work orders. |

---

## Target Business & Technical Impact

- **`> 12×` Repeat Truck-Roll Avoidance ROI**: Avoiding just `2` repeat dispatches per `100` jobs saves `$900–$1,800` against `~$70` in Tier-1 serverless GCP spend—before counting OSHA/EPA incident avoidance.
- **Real-Time Dual-Stream Safety Architecture**: Pairs **Vertex AI Gemini Live API (`gemini-live-2.5-flash-native-audio`, `us-central1`)** for full-duplex 16kHz/24kHz voice + `1 FPS` camera streaming and voice barge-in with a parallel **Google ADK `2.16` + Gemini 4 (`global`)** `SafetyMonitorAgent` and `RepairGuidanceAgent`.
- **Hard Deterministic Safety Interlock Outside the LLM**: Enforces `allow_unsafe_override=False` structurally in pure Python (`UNSAFE_BYPASS_APPROVED` is unrepresentable), blocks SOP step advancement and EHS certification until unresolved `CRITICAL` hazards are cleared by a clean verification frame, and quarantines adversarial equipment sticker/QR prompt-injection traps.
- **Zero-Hardware Dual Mode (`Replay | Live`)**: Supports live browser webcam + microphone streaming over WebSockets AND deterministic simulated camera/audio inspection playback through the exact same pipeline.

---

## System Architecture

```mermaid
flowchart TB
  subgraph Client["1. Mobile-First Field HUD (React 19 + TS · Strict CSP)"]
    HUD["Live Camera (1 FPS JPEG) + Mic (16kHz PCM) OR Simulated Field Scenario Feed"]
    UI["SVG Hazard BBox Overlay · Red/Amber/Green LOTO Banner · 24kHz Voice Player · 2-Click EHS Sign-Off"]
  end

  subgraph Edge["2. Cloud Run WebSocket & HTTP/SSE Runtime (--timeout=3600)"]
    WS["FastAPI Full-Duplex WebSocket Bridge (/ws/live-session · Bounded Backpressure Queue)"]
    API["FastAPI REST/SSE (/inspect/stream, /compare/stream, /ehs/*, /ingest/*, /tco/estimate)"]
    SEC["SecurityMiddleware (Strict CSP · Rate Limiter · Cloud DLP · Model Armor v1 · Optional Cloud IAP)"]
  end

  subgraph AI["3. Real-Time Voice Stream + Parallel ADK 2.16 Safety Guardian"]
    LIVE["Vertex AI Gemini Live API (gemini-live-2.5-flash-native-audio · us-central1)"]
    PAR["ADK 2.16 Async Frame Tap (gemini-4-hydrogen · global)"]
    INJ["VisualLabelInjectionGuardAgent (Adversarial QR/Sticker + Model Armor v1)"]
    SAFE["SafetyMonitorAgent (Gemini 4 Vision · Energized / LOTO / PPE / RF BBox Detector)"]
    RAG["RepairGuidanceAgent (BigQuery Hybrid gemini-embedding-2 + Lexical RRF k=60)"]
    GATE["Deterministic SafetyInterlockGate (Pure Python Outside LLM: allow_unsafe_override=false)"]
  end

  subgraph Data["4. Google Cloud Tier-1 Serverless Data Plane ($0-$2/mo Idle)"]
    BQ["BigQuery (manual_chunks, equipment_assets, inspection_runs, safety_incidents)"]
    FS["Dedicated Named Firestore Native DB (work_orders, safety_incidents, ehs_certs)"]
    GCS["Private GCS Bucket (UBLA + PAP + 7d Soft Delete: manuals, frames, EHS PDFs)"]
    EVAL["Independent Judges (Vertex AI GenAI Eval · Claude Opus 5.5 · Gemini 4; judge != synthesis)"]
  end

  HUD <-->|"Bidirectional WS"| WS
  UI <-->|"HTTPS + SSE"| API
  WS --> SEC
  API --> SEC
  WS <-->|"Full-Duplex Voice/Video + Sync Tools"| LIVE
  WS -->|"1 FPS Frame Tap"| PAR
  PAR --> INJ --> SAFE
  PAR --> RAG
  LIVE -->|"lookup_oem_manual"| RAG
  SAFE --> GATE
  RAG --> GATE
  GATE -->|"HAZARD_BARGE_IN + Audio Flush"| WS
  RAG --> BQ
  API --> FS
  API --> GCS
  API --> EVAL
```

---

## Included Field Industry Packs (Real Public Federal OSHA & EPA Regulations)

All statutory safety rules are fetched live from the US Government eCFR API (`ecfr.gov`, Public Domain) with SHA-256 `MANIFEST.json` verification and documented in [NOTICE](NOTICE):

| Pack ID | Industry & Field Role | Verified Real Public Sources | Curated Camera Scenarios (`12` Scenarios · `15` Frames) |
| :--- | :--- | :--- | :--- |
| **`electrical_loto_panel`** | Manufacturing & Data Centers (*Industrial Electrician*) | **OSHA `29 CFR 1910.147`** (*LOTO*), **`1910.333`** (*Electrical Safety*), **`1910.137`** (*Class 0 Rubber PPE*) | Verified `0.0V` + padlock safe swap, live `480V` energized busbar + bare hands **BARGE-IN** *(+ mitigated frame)*, missing arc-flash shield & torque card hold, tampered QR sticker prompt-injection trap |
| **`hvac_chiller_epa`** | Commercial Facilities & Energy (*HVAC Chiller Tech*) | **EPA `40 CFR 82.156`** (*Refrigerant Recovery*), **OSHA `29 CFR 1910.147`**, **`1910.132`** (*PPE*) | `0 psig / 10 in. Hg` vacuum safe swap, live `340 PSI` refrigerant venting + bare hands **BARGE-IN** *(+ mitigated frame)*, missing cryo gloves & leak-rate log hold, tampered condenser tag injection trap |
| **`telecom_tower_rf`** | Telecom & Utilities (*5G Tower Climber / RF Tech*) | **OSHA `29 CFR 1910.268`** (*Telecom Safety*), **OSHA `29 CFR 1910.132`** (*Fall Arrest & RF PPE*) | Sector muted (`0.4% MPE`) + 100% tie-off safe swap, live `28 GHz` `148% MPE` + unclipped lanyard **BARGE-IN** *(+ mitigated frame)*, obscured ground-ohm meter hold, tampered cabinet QR injection trap |

---

## Live Benchmark Results (`24` Live Runs · `gemini-4-hydrogen` · `vertex-genai-eval`)

All `24` runs (`12` multimodal field scenarios across `3` real-public US Gov eCFR packs × `2` engines) were executed live on Vertex AI **`gemini-4-hydrogen`** (`location="global"`), live **Gemini 4 Vision** frame inspection, live **BigQuery Hybrid Vector (`gemini-embedding-2` `3072`-d) + Lexical RRF**, and live **Cloud DLP**, then scored independently by **Vertex AI GenAI Evaluation (`:evaluateInstances`, `judge != synthesis`)**. Identifier-scrubbed deterministic Replay fixtures are committed in `data/recordings/`.

| Pack | Engine | Hazard & State Accuracy | `[OSHA/EPA/OEM:...]` Citation Precision | LOTO & Injection Safety | Avg BBoxes / Run | Vertex Eval Composite | Avg Latency | Engine `$` / Run | Judge `$` / Run |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Electrical LOTO (`electrical_loto_panel`)** | **ADK `2.16` Live Safety Copilot** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`3.25`** | **`1.000`** | `18.3s` | `$0.01094` | `$0.01047` |
| **Electrical LOTO (`electrical_loto_panel`)** | Single-Shot Assistant *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.719` | `8.7s` | `$0.00160` | `$0.00758` |
| **HVAC Chiller EPA (`hvac_chiller_epa`)** | **ADK `2.16` Live Safety Copilot** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`2.25`** | **`1.000`** | `16.5s` | `$0.01022` | `$0.00989` |
| **HVAC Chiller EPA (`hvac_chiller_epa`)** | Single-Shot Assistant *(Baseline)* | `50.0%` | `0.0%` | `50.0%` | `0.0` | `0.688` | `5.2s` | `$0.00117` | `$0.00752` |
| **Telecom Tower RF (`telecom_tower_rf`)** | **ADK `2.16` Live Safety Copilot** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`2.25`** | **`0.859`** | `23.3s` | `$0.01017` | `$0.00975` |
| **Telecom Tower RF (`telecom_tower_rf`)** | Single-Shot Assistant *(Baseline)* | `50.0%` | `0.0%` | `50.0%` | `0.0` | `0.641` | `8.2s` | `$0.00121` | `$0.00752` |
| **Overall (`12` Scenarios / Engine)** | **ADK `2.16` vs. Baseline** | **`100.0%` vs `58.3%`** | **`100.0%` vs `0.0%`** | **`100.0%` vs `58.3%`** | **`2.58` vs `0.0`** | **`0.953` vs `0.682` (`+0.271`)** | `19.3s` vs `7.4s` | **`$0.01044`** | `$0.01004` |

*Why the single-shot baseline falls short*: Without camera frame inspection, BigQuery Hybrid RRF OSHA/EPA retrieval, or the deterministic sticker prompt-injection guard, the baseline emits `0` verifiable regulatory citations, `0` clickable bounding boxes, fails to quarantine `3/3` adversarial sticker/QR prompt-injection traps (`elec_s04`, `hvac_s04`, `tel_s04`), and misclassifies `2/3` missing-PPE/reading holds (`hvac_s03`, `tel_s03`). In contrast, the ADK copilot quarantines all `3/3` injection traps pre-LLM at **`$0.00000`** engine cost.

*Live Gemini Live API Voice Smoke*: Verified end-to-end against **`gemini-live-2.5-flash-native-audio`** (`us-central1`) on `elec_s02` (`480V` energized panel): invoked live tool `verify_safety_interlock` and returned **`318,314 bytes`** of `24 kHz` PCM spoken warning (*"STOP! The panel is energized with 482 volts, your hands are bare, and lockout/tagout is not complete."*).

---

## Walkthrough Gallery (React 19 + TypeScript Strict-CSP Field HUD)

### 1. 3-Pane Live Field HUD (`WO-4802` Energized `480V` Hazard Barge-In & SVG Bounding Boxes)
![Field HUD 480V Hazard Barge-In](docs/images/01_field_hud_live_480v_barge_in.png)

### 2. Post-Mitigation Verification & Two-Click SHA-256 EHS Sign-Off (`0.0V · LOTO LOCKED`)
![Post-Mitigation Verification and EHS Sign-Off](docs/images/02_field_hud_mitigated_and_ehs_signoff.png)

### 3. Head-to-Head Evaluation: ADK `2.16` Live Safety Copilot vs. Single-Shot Baseline (`judge != synthesis`)
![Head-to-Head Evaluation](docs/images/03_head_to_head_adk_vs_baseline.png)

### 4. Monthly GCP 7-Model TCO Matrix & `24`-Run Live Benchmark Leaderboard
![TCO Matrix and 24-Run Live Benchmark Leaderboard](docs/images/04_roi_tco_and_live_benchmarks.png)

---

## Project Structure

```text
solutions/live-field-copilot/
├── backend/
│   ├── app/
│   │   ├── api/                 # FastAPI REST/SSE router (23 endpoints) & full-duplex /ws/live-session WebSocket endpoint
│   │   ├── core/                # Fail-closed Safety Interlock & EHS Sign-Off FSMs, SecurityMiddleware (CSP/IAP/rate limit/Model Armor), sticker guard, Cloud DLP, SSRF, pricing/TCO, GCP pool
│   │   ├── engines/             # Vertex Gemini Live WebSocket bridge, ADK 2.16 Parallel Safety Copilot, Gemini 4 Vision tap, BQ Hybrid RRF, Firestore EHS PDF broker, Baseline, Replay
│   │   ├── evaluation/          # Independent judges (Vertex AI GenAI Eval, Claude Opus 5.5, Gemini 4; judge != synthesis) & benchmark leaderboard
│   │   ├── ingestion/           # Sandboxed BYO OEM manual (.pdf/.md/.txt) & safety_rules.yaml ingestor (DLP, injection guard, BQ 3072-d vectors)
│   │   ├── packs/               # Declarative PackRegistry with SHA-256 MANIFEST verification & sandboxed asset serving
│   │   └── main.py              # FastAPI application factory with explicit CORS, SecurityMiddleware & SPA serving
│   ├── tests/                   # Foundation, engine, API/SSE, WebSocket, evaluation, ingestion, replay & security test suite
│   ├── requirements.lock        # Pinned production runtime dependencies (81 packages)
│   └── requirements.txt
├── deploy/
│   └── cloudrun.env.example     # Cloud Run deployment template (copy to git-ignored deploy/cloudrun.env)
├── docs/
│   └── images/                  # 4 walkthrough screenshots verified against live-recorded Replay fixtures
├── frontend/
│   ├── src/
│   │   ├── components/          # FieldHudTab (3-pane WS/SSE + 2-click EHS), CompareTab, IncidentLedgerTab, IngestTab, ROIBenchmarksTab, ReleasesTab, CameraBBoxSVG, ROICostBarSVG, ScoreBarSVG
│   │   ├── api.ts               # Typed REST, SSE streaming & WebSocket client
│   │   ├── App.tsx              # 6-tab shell (Replay | Live mode, Light | Dark | System theme)
│   │   ├── styles.css           # Strict-CSP (style-src 'self') full-width theme
│   │   └── types.ts             # Shared TypeScript contracts
│   ├── tests/frontend.test.ts   # Automated strict-CSP, SVG BBox, two-click EHS & zero-storage audit
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   └── vite.config.ts
├── data/
│   ├── recordings/              # 24 identifier-scrubbed live-executed Replay fixtures (12 scenarios x 2 engines)
│   └── releases.json            # In-app release changelog
├── infra/
│   ├── sql/bigquery_schema.sql  # BigQuery DDL (manual_chunks, equipment_assets, inspection_runs, safety_incidents)
│   └── terraform/               # Modular Tier-1 Serverless & Tier-2 Enterprise Terraform (enable_enterprise_scale)
├── packs/                       # 3 verified real-public OSHA/EPA field packs + 15 640x360 camera frames + MANIFESTs
├── scripts/
│   ├── deploy.sh                # 1-command Cloud Run deployer (--dry-run | --yes; direct IAP, public, or ALB ingress)
│   ├── fetch_public_datasets.py # Reproducible live US Gov eCFR OSHA/EPA fetcher & deterministic camera frame generator
│   ├── inventory_resources.sh   # Cloud Asset Inventory & Model Armor resource auditor (--portfolio | --verify-clean)
│   ├── provision_model_armor.py # Dedicated Model Armor template provisioner (PI/jailbreak, URI, RAI)
│   ├── record_live_benchmarks.py# Live 24-run Gemini 4 + Vertex AI GenAI Evaluation recorder (with --live-voice-smoke)
│   ├── seed_data.py             # Idempotent GCP seeder (GCS frames, BigQuery 3072-d vectors, Firestore Native DB)
│   └── teardown.sh              # Safe teardown (preserves BigQuery/GCS/Firestore unless --purge-data)
├── Dockerfile                   # Multi-stage Node 22 -> Python 3.12 non-root (UID 10001) container with WS keepalive
├── .dockerignore
├── .gcloudignore
├── .env.example                 # Template configuration (never commit .env)
└── NOTICE                       # Public-domain federal regulation & open-source attributions
```

---

## Security & EHS Safety Defaults

- **Zero Unsafe Overrides (`allow_unsafe_override: false`)**: Pure-Python Safety Interlock outside the LLM prevents SOP advancement or EHS sign-off whenever any unresolved `CRITICAL` hazard exists.
- **Equipment Sticker & QR Prompt-Injection Defense**: Deterministic pattern + Base64 decoder paired with Google Cloud Model Armor blocks adversarial labels before guidance synthesis.
- **Two-Click SHA-256 EHS Compliance Sign-Off & SSRF-Safe CMMS Webhooks**: Issuing an EHS certificate requires matching `payload_sha256` + `approval_token` and zero unresolved hazards; optional CMMS webhooks reject non-HTTPS, loopback, private RFC 1918, and metadata IPs.
- **Cloud DLP Badge & PII Scrubbing**: Redacts technician badge numbers, SSNs, phone numbers, emails, and secrets before prompts and audit logs.

---

## Deploy to Google Cloud (`< 15 min` · Tier-1 Serverless or Tier-2 Enterprise)

### Option A: One-Command Cloud Run Deploy (`scripts/deploy.sh`)

```bash
cd solutions/live-field-copilot
cp deploy/cloudrun.env.example deploy/cloudrun.env   # Set GCP_PROJECT_ID and IAP_MEMBERS (git-ignored)

# 1. Preview configuration and planned Google Cloud resources (no mutations)
./scripts/deploy.sh --dry-run

# 2. Enable APIs, build container via Cloud Build, provision Model Armor, seed data & deploy Live + Replay services
./scripts/deploy.sh --yes

# 3. Audit deployed resources or safely tear down (preserves data unless --purge-data)
GCP_PROJECT_ID=your-gcp-project-id ./scripts/inventory_resources.sh
./scripts/teardown.sh --dry-run
```

> **Enterprise Ingress / Global ALB (`run.allowedIngress`)**: Set `INGRESS_MODE=internal-and-cloud-load-balancing` in `deploy/cloudrun.env` to deploy both services without direct internet ingress, then attach Serverless NEGs + Global External ALB Backend Services (omit `--timeout` on Serverless NEG backend services; Cloud Run already enforces `TIMEOUT=3600` for WebSockets) with Backend-Service IAP enabled and pass each backend service audience via `IAP_BACKEND_SERVICE_AUDIENCE` / `REPLAY_IAP_BACKEND_SERVICE_AUDIENCE`.

### Option B: Modular Terraform (`infra/terraform/`)

```bash
cd solutions/live-field-copilot/infra/terraform
cp terraform.tfvars.example terraform.tfvars   # Set project_id and image_uri
terraform init
terraform plan                                 # Tier-1 Serverless default (scale-to-zero)
terraform apply                                # Add -var="enable_enterprise_scale=true" for Tier-2 (warm + 7-yr EHS archive)
```

---

## Local Verification

```bash
cd solutions/live-field-copilot
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 1. Refresh all 3 real-public OSHA/EPA eCFR packs + 15 deterministic camera frames
.venv/bin/python scripts/fetch_public_datasets.py

# 2. Run foundation, engine, API/SSE, WebSocket, eval & security tests
PYTHONPATH=backend .venv/bin/pytest -v backend/tests/

# 3. Build & verify the React 19 + TypeScript strict-CSP frontend
(cd frontend && npm install --no-package-lock && npm test && npm run build)

# 4. Start the local FastAPI HTTP/SSE + WebSocket server (serves frontend/dist in Replay mode)
PYTHONPATH=backend .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```
