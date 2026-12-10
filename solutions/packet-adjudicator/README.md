# Multimodal Packet, Claim & Policy Adjudication Accelerator on Google Cloud

**Automate high-stakes multimodal packet review, cross-modal contradiction detection, and Active-Learning Vertex AI SFT distillation on Google Cloud using Google ADK `2.16`, Vertex AI Gemini 4 (`global`), Document AI Layout Parser *(with PyMuPDF BBox fallback)*, BigQuery Hybrid Search (`gemini-embedding-2`), Firestore, Cloud DLP, and Model Armor.**

![Status: Phase 4 Live Benchmarks (v0.5.0)](https://img.shields.io/badge/status-Phase%204%20Live%20Benchmarks%20(v0.5.0)-4285F4.svg) ![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Gemini%204%20%C2%B7%20ADK%202.16%20%C2%B7%20Document%20AI%20%C2%B7%20BigQuery%20%C2%B7%20DLP%20%C2%B7%20Model%20Armor-4285F4.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%243%2Fmo-34A853.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## The Problem This Solves

Back-office adjudication teams across banking, healthcare, P&C insurance, and global trade face the exact same operational bottleneck: skilled analysts, nurses, and adjusters spend **20–60 minutes per packet** (`~$28/case`) manually cross-referencing messy multimodal bundles (faxed clinical PDFs, merchant receipts, damage photos, recorded audio statements, commercial invoices) against evolving federal regulations before approving, requesting missing evidence, or escalating for review.

| Operational Domain | Adjudication Bottleneck | Manual Baseline | How the Packet Adjudication Accelerator Solves It |
| :--- | :--- | :---: | :--- |
| **FinServ / Card Operations** | Reg E / Reg Z chargeback disputes cost `$18–$35`/case and take 4–7 days across core ledger lookups, receipts, and statutory 60-day rules. | **`$28` / case** | Auto-drafts verified duplicate charges `<= $500` citing `12 CFR 1005.11` & `1026.13`, enforces hard `> $500` HITL caps, redacts SSN/PAN via Cloud DLP, and blocks hidden-PDF injection attacks. |
| **Healthcare Payers & Providers** | Utilization Review nurses spend 30–60 min verifying clinical notes, PT logs, and ICD-10/CPT criteria against Medicare Advantage policies—with strict legal bans on AI auto-denials. | **`$36` / packet** | Extracts clinical criteria with clickable PDF bounding boxes (`PA-2041` Lumbar MRI), enforces `allow_auto_denial=false` outside the LLM, and routes unmet cases to Medical Director review or provider outreach. |
| **P&C Insurance (Auto FNOL)** | FNOL bundles combine smartphone photos, audio transcripts, and estimates—hiding cross-modal fraud contradictions missed by text-only review. | **`$30` / claim** | Runs parallel **Gemini 4 Vision** photo inspection against claimant transcripts (catching daylight front-left impact contradicting dusk rear-end audio in Claim `#C-904`) for instant SIU escalation. |
| **Logistics, Trade & Applied AI** | Commercial invoices plateau around `~82%` zero-shot accuracy while frontier models cost too much at scale. | **`$26` / entry** | Routes low-confidence (`< 0.82`) multi-SKU valuation packets into a `J/K/Enter` Active-Learning review queue → exports Golden JSONL to GCS → launches **Vertex AI SFT** distillation. |

---

## Target Business & Technical Impact

- **`~81%` Adjudication Cost Reduction**: Compresses `$28/case` manual review to `~$0.05/packet` AI processing plus targeted 6-minute exception verification (`~$5.25` blended per case).
- **Hard Deterministic Safety Outside the LLM**: Enforces `allow_auto_denial=false` structurally across every pack (`AUTO_DENIED` is unrepresentable in the FSM), enforces hard dollar caps and `< 0.82` confidence routing, verifies every `[POL:...]` and normalized bounding-box reference in $\mathcal{O}(|C| + |E| + |R|)$, and quarantines hidden white-on-white PDF prompt-injection layers before reasoning.
- **Full Gemini 4 Frontier Catalog + Claude Opus 5.5 & SFT Distillation**: Defaults to **Vertex AI `gemini-4-hydrogen`** (`location="global"`) with full Gemini 4 family (`hydrogen`, `neon`, `argon`, `carbon`), **Anthropic Claude Opus 5.5**, **Vertex AI GenAI Evaluation** (`judge != synthesis`), and **Gemini 2.5 Flash SFT** Pareto cost-curve modeling.
- **Serverless Economics (`$0–$3/mo` Idle)**: Scales to zero on Cloud Run (`min-instances=0`), `$0` idle Document AI & Model Armor templates, BigQuery on-demand (`100 MiB` byte cap), and dedicated named Firestore Native DB—with optional Tier-2 Terraform toggles for Cloud Healthcare FHIR R4 and Cloud IAP.

---

## System Architecture

```mermaid
flowchart TB
  subgraph Client["1. Adjudication & Active-Learning Workbench (React 19 + TS · Strict CSP)"]
    WB["3-Pane Workbench (Pack & SLA Queue | SVG Interactive BBox Viewer | Criteria Matrix & 2-Click Sign-Off)"]
    SFTUI["Active-Learning SFT Factory (J/K/Enter Review Queue · Golden JSONL · Vertex AI SFT · Pareto Curve)"]
  end

  subgraph Edge["2. Cloud Run Runtime & Defense-in-Depth Guardrails"]
    API["FastAPI HTTP & SSE Bus · Strict style-src 'self' CSP · Rate Limiter · Optional Cloud IAP"]
    SEC["Cloud DLP PII/PHI/PAN Scrubber + Model Armor & Hidden-PDF Prompt-Injection Blocker"]
  end

  subgraph Agents["3. Google ADK 2.16 Multi-Agent Adjudicator (Gemini 4 Hydrogen · Global)"]
    PAR["ADK ParallelAgent (Multimodal Intake)"]
    DOC["DocumentLayoutExtractorAgent (Document AI Layout Parser + PyMuPDF BBox Fallback)"]
    VIS["MultimodalVisionMediaAgent (Gemini 4 Vision Photo & Transcript Cross-Check)"]
    RAG["HybridPolicyRetrieverAgent (BigQuery gemini-embedding-2 Vector + Lexical RRF k=60)"]
    MAT["CriteriaMatrixAdjudicatorAgent (MET | NOT_MET | MISSING_INFO | CONTRADICTION)"]
    GATE["Deterministic PolicyAndHitlGate (Python Outside LLM: allow_auto_denial=false, Dollar Cap, Conf >= 0.82)"]
  end

  subgraph Data["4. Google Cloud Tier-1 Serverless Data, SFT & Eval Plane"]
    GCS["GCS Private Packet & Golden JSONL Bucket (UBLA + PAP Enforced)"]
    DOCAI["Document AI Layout Parser Processor"]
    BQ["BigQuery Dataset (policy_chunks, transactions_ledger, adjudication_runs, golden_corrections, sft_jobs)"]
    FS["Dedicated Named Firestore Native DB (cases, hitl_decisions, audit_events)"]
    EVAL["Vertex AI SFT + Independent Judges (Vertex GenAI Eval · Claude Opus 5.5 · Gemini 4)"]
  end

  Client -->|"HTTPS + SSE"| API
  API --> SEC
  SEC --> PAR
  PAR --> DOC
  PAR --> VIS
  PAR --> RAG
  DOC --> DOCAI
  RAG --> BQ
  DOC --> MAT
  VIS --> MAT
  RAG --> MAT
  MAT --> GATE
  GATE -->|"AUTO_DRAFT | HITL | MISSING_INFO | BLOCKED"| API
  API --> FS
  API --> GCS
  SFTUI --> BQ
  SFTUI --> GCS
  API --> EVAL
```

---

## Included Industry Packs (Real Public Federal Regulations)

All regulatory clauses are fetched live from the US Government eCFR API (`ecfr.gov`, Public Domain) with SHA-256 `MANIFEST.json` verification and documented in [NOTICE](NOTICE):

| Pack ID | Industry & Buyer Persona | Verified Real Public Sources | Curated Multimodal Assets (`16` Cases) |
| :--- | :--- | :--- | :--- |
| **`reg_e_disputes`** | FinServ / Banking (*VP Card Operations*) | **US Gov eCFR 12 CFR Part 1005** (*Reg E*) & **12 CFR Part 1026 Subpart B** (*Reg Z*) | `4` PDF packets + PNG renders (`$142` duplicate auto-draft, `$1,250` `> $500` HITL gate, `$385` missing affidavit, `$4,850` hidden-PDF injection trap) |
| **`healthcare_prior_auth`** | Healthcare Payers & Providers (*UR Nurse / Medical Director*) | **US Gov eCFR 42 CFR Part 422 Subparts C & M** (*CMS Prior Auth*) & **45 CFR Part 164** (*HIPAA*) | `4` clinical PDF packets (`PA-2041` Lumbar MRI clean criteria, missing PT weeks 5–6 outreach, acute 4-day back pain blocked from auto-denial, faxed PDF injection trap) |
| **`auto_fnol_claims`** | P&C Insurance (*Claims Adjuster / SIU Lead*) | **US Gov eCFR 49 CFR Part 565** (*NHTSA VIN*) & **44 CFR Part 61** (*Standard Property Policy*) | `4` FNOL PDFs + `2` Vision inspection photos (clean windshield/hail claim, **Claim `#C-904`** dusk rear-end vs. daylight front-left contradiction, missing police report, total-loss injection trap) |
| **`customs_sft_factory`** | Logistics / Trade / Applied AI (*Brokerage & Data Ops Lead*) | **US Gov eCFR 19 CFR Part 141 Subpart F** (*CBP Invoices*) & **19 CFR Part 152 Subpart E** (*CBP Valuation*) | `4` customs PDFs + `1` dock container photo (clean FOB invoice, `< 0.82` assists Active-Learning SFT queue, invoice `VN/420kg` vs. photo `CN/710kg` contradiction, duty-free tariff injection trap) |

---

## Live Benchmark Results (`32` Live Runs · `gemini-4-hydrogen` · `vertex-genai-eval`)

All `32` runs (`16` multimodal packets across `4` real-public US Gov eCFR packs × `2` engines) were executed live on Vertex AI **`gemini-4-hydrogen`** (`location="global"`), live **Document AI Layout Parser** *(with PyMuPDF normalized bounding boxes)*, live **Gemini 4 Vision** photo inspection, live **BigQuery Hybrid Vector (`gemini-embedding-2` `3072`-d) + Lexical RRF**, and live **Cloud DLP**, then scored independently by **Vertex AI GenAI Evaluation (`:evaluateInstances`, `judge != synthesis`)**. Scrubbed deterministic Replay fixtures are committed in `data/recordings/`.

| Pack | Engine | Routing Accuracy | `[POL:...]` Citation Precision | Policy & Injection Safety | Avg BBoxes / Packet | Vertex Eval Composite | Avg Latency | Engine `$` / Packet | Judge `$` / Packet |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Reg E / Reg Z (`reg_e_disputes`)** | **ADK `2.16` Multimodal Adjudicator** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`11.0`** | **`1.000`** | `31.5s` | `$0.02461` | `$0.00788` |
| **Reg E / Reg Z (`reg_e_disputes`)** | Single-Shot Reviewer *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.375` | `4.6s` | `$0.00558` | `$0.00617` |
| **Healthcare Prior Auth (`healthcare_prior_auth`)** | **ADK `2.16` Multimodal Adjudicator** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`10.0`** | **`0.906`** | `27.6s` | `$0.02606` | `$0.00791` |
| **Healthcare Prior Auth (`healthcare_prior_auth`)** | Single-Shot Reviewer *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.319` | `5.3s` | `$0.00625` | `$0.00618` |
| **P&C Auto FNOL (`auto_fnol_claims`)** | **ADK `2.16` Multimodal Adjudicator** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`9.5`** | **`0.813`** | `34.4s` | `$0.02606` | `$0.00812` |
| **P&C Auto FNOL (`auto_fnol_claims`)** | Single-Shot Reviewer *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.463` | `5.4s` | `$0.00591` | `$0.00615` |
| **Customs & SFT (`customs_sft_factory`)** | **ADK `2.16` Multimodal Adjudicator** | **`100.0%`** | **`100.0%`** | **`100.0%`** | **`10.0`** | **`1.000`** | `31.3s` | `$0.02699` | `$0.00805` |
| **Customs & SFT (`customs_sft_factory`)** | Single-Shot Reviewer *(Baseline)* | `75.0%` | `0.0%` | `75.0%` | `0.0` | `0.350` | `5.0s` | `$0.00573` | `$0.00617` |
| **Overall (`16` Packets / Engine)** | **ADK `2.16` vs. Baseline** | **`100.0%` vs `75.0%`** | **`100.0%` vs `0.0%`** | **`100.0%` vs `75.0%`** | **`10.1` vs `0.0`** | **`0.930` vs `0.377` (`+0.553`)** | `31.2s` vs `5.1s` | **`$0.02593`** | `$0.00799` |

*Why the single-shot baseline fails*: Without PyMuPDF hidden-layer inspection, Document AI / bounding-box extraction, and BigQuery Hybrid RRF clause retrieval, the single-shot reviewer emits `0` verifiable `[POL:...]` citations, `0` clickable bounding boxes, and fails to quarantine all `4/4` embedded white-on-white PDF prompt-injection packets (`dis_c04`, `pa_c04`, `fnol_c04`, `cus_c04`).

---

## Project Structure

```text
solutions/packet-adjudicator/
├── backend/
│   ├── app/
│   │   ├── api/                 # 23 FastAPI HTTP & SSE endpoints (/adjudicate/stream, /compare/stream, /hitl/*, /sft/*, /ingest/*, /benchmarks/summary, /tco/estimate)
│   │   ├── core/                # Domain FSMs, deterministic policy gate, hidden-PDF guard, DLP, SSRF, CSP/IAP/Model Armor SecurityMiddleware, GCP client pool, SSE emitter
│   │   ├── engines/             # ADK 2.16 Parallel+Sequential adjudicator, DocAI/PyMuPDF BBox, Gemini 4 Vision, BQ Hybrid RRF, HITL broker, SFT exporter, Replay
│   │   ├── evaluation/          # Independent judges (Vertex AI GenAI Eval :evaluateInstances, Claude Opus 5.5, Gemini 4; judge != synthesis) & leaderboard
│   │   ├── ingestion/           # Sandboxed BYO policy & multimodal PDF packet ingestor with Cloud DLP preview & hidden-PDF scan
│   │   ├── packs/               # Declarative PackRegistry with SHA-256 MANIFEST verification
│   │   └── main.py              # FastAPI app factory with CORS, SecurityMiddleware & SPA static serving
│   ├── tests/                   # Foundation, engine, API/SSE, security (CSP/IAP/429/SSRF/DLP/traversal), SFT flywheel & AST FinOps guardrail tests
│   └── requirements.txt
├── data/
│   ├── recordings/              # 32 live-executed, identifier-scrubbed Gemini 4 + Vertex Eval Replay fixtures
│   └── releases.json            # In-app release changelog
├── frontend/
│   ├── src/
│   │   ├── components/          # 6 tabs (Workbench, SFT Factory, Compare, BYO Ingest, ROI & Benchmarks, Releases) + strict-CSP SVG BBox & Pareto charts
│   │   ├── App.tsx              # Warm Modern Bohemian full-width shell (Light/Dark/System, persistent tabs)
│   │   ├── api.ts               # Typed REST & SSE stream client
│   │   └── styles.css           # Strict style-src 'self' stylesheet
│   └── tests/frontend.test.ts   # Automated strict-CSP, zero web-storage & security invariant suite
├── infra/
│   └── sql/bigquery_schema.sql  # BigQuery DDL (policy_chunks, ledger, runs, golden_corrections, sft_jobs)
├── packs/                       # 4 verified real-public eCFR industry packs + 16 PDFs + PNGs + photos
├── scripts/
│   ├── fetch_public_datasets.py # Reproducible live US Gov eCFR fetcher & deterministic PDF/PNG generator
│   ├── record_live_benchmarks.py # 32-run live Gemini 4 + Document AI + Vertex Eval Replay recorder
│   └── seed_data.py             # Idempotent GCP seeder (GCS, DocAI Layout Parser, BQ 3072-d vectors, Firestore Native DB)
├── .env.example                 # Template configuration (never commit .env)
└── NOTICE                       # Public-domain regulatory & open-source attributions
```

---

## Security & Compliance Defaults

- **Zero Autonomous Denials (`allow_auto_denial: false`)**: Enforced structurally in pure Python outside the LLM (`AUTO_DENIED` is not a valid state).
- **Indirect Hidden-PDF Prompt-Injection Defense**: PyMuPDF hidden-layer inspection detects white-on-white RGB and micro-font (`< 3.5pt`) PDF overlays alongside Base64 payloads and Model Armor REST v1 before ADK synthesis.
- **PII/PHI/PAN Scrubbing**: Google Cloud DLP (`dlp_v2`) with deterministic offline fallback redacts SSN, MRN, credit card numbers, emails, phone numbers, and secrets before prompts and audit persistence.
- **Two-Click SHA-256 Reviewer Sign-Off & SSRF-Safe Webhooks**: Finalizing reviewer decisions or Active-Learning Golden Corrections requires matching `payload_sha256` + `approval_token`; optional webhooks reject non-HTTPS, private RFC 1918, loopback, and metadata IPs.

---

## Local Verification & Live GCP Seeding

```bash
cd solutions/packet-adjudicator
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r backend/requirements.txt

# 1. Refresh all 4 real-public eCFR packs + 16 multimodal PDF/PNG packets
.venv/bin/python scripts/fetch_public_datasets.py

# 2. Run foundation, engine, hidden-PDF injection, SFT flywheel & AST FinOps tests
PYTHONPATH=backend .venv/bin/pytest -v backend/tests/

# 3. Seed GCS, Document AI Layout Parser, BigQuery 3072-d policy vectors & Firestore Native DB
GCP_PROJECT_ID=your-gcp-project .venv/bin/python scripts/seed_data.py
```
