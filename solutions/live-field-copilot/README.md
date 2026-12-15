# Live Field-Technician Visual Copilot & Safety Guardian on Google Cloud

**Hands-free multimodal field service guidance and deterministic OSHA/EPA hazard barge-in on Google Cloud using Vertex AI Gemini Live API (`gemini-live-2.5-flash-native-audio`), Google ADK `2.16` + Gemini 4 (`global`), BigQuery Hybrid Search (`gemini-embedding-2`), Firestore, Cloud DLP, and Model Armor.**

![Status: Phase 3 Field HUD UI (v0.4.0)](https://img.shields.io/badge/status-Phase%203%20Field%20HUD%20UI%20(v0.4.0)-4285F4.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%20Live%20API%20%C2%B7%20Gemini%204%20%C2%B7%20ADK%202.16%20%C2%B7%20BigQuery%20%C2%B7%20Firestore%20%C2%B7%20Model%20Armor-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%242%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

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
│   ├── tests/                   # Foundation, engine, API/SSE, WebSocket, evaluation, ingestion & security test suite
│   └── requirements.txt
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
│   └── releases.json            # In-app release changelog
├── infra/
│   └── sql/bigquery_schema.sql  # BigQuery DDL (manual_chunks, equipment_assets, inspection_runs, safety_incidents)
├── packs/                       # 3 verified real-public OSHA/EPA field packs + 15 640x360 camera frames + MANIFESTs
├── scripts/
│   ├── fetch_public_datasets.py # Reproducible live US Gov eCFR OSHA/EPA fetcher & deterministic camera frame generator
│   └── seed_data.py             # Idempotent GCP seeder (GCS frames, BigQuery 3072-d vectors, Firestore Native DB)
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
