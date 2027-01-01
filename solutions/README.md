# Google Cloud Enterprise AI Accelerators (`solutions/`)

![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Vertex%20AI%20%C2%B7%20ADK%20%C2%B7%20BigQuery%20%C2%B7%20Cloud%20Run-4285F4.svg) ![Deploy Standard](https://img.shields.io/badge/deploy-Terraform%20%2B%20Cloud%20Run%20(%3C15m)-FBBC04.svg) ![Tier-1 Idle](https://img.shields.io/badge/tier--1%20idle-%240--%243%2Fmo-34A853.svg)

Production-oriented, turnkey Google Cloud **Enterprise AI Accelerators** and **Vertical Starters** built on Google Cloud's official [Agentic AI](https://docs.cloud.google.com/architecture/agentic-ai-overview), [Generative AI](https://docs.cloud.google.com/architecture/genai-overview), and [ML Applications & Operations](https://docs.cloud.google.com/architecture/ai-ml/ml-application-operations-architecture-guides) reference architectures.

---

## Published Solutions

Solutions are added here incrementally as each standalone app is implemented, tested, and verified on Cloud Run:

| Solution | Problem Solved & Business Impact | Industries | Core GCP AI Stack | Status |
| :--- | :--- | :--- | :--- | :---: |
| [**Risk & Contagion Intelligence (`enterprise-graphrag`)**](enterprise-graphrag/README.md) | Traces 2–4 hop supply chain, sanctions, and contract contagion missed by flat vector RAG (`0.00` → `0.88–1.00` multi-tier recall; `6–16h` manual audits reduced to seconds at `$0.003–$0.006`/query) | Supply Chain, Banking AML, Legal M&A | BigQuery Property Graph (ISO GQL), Spanner Graph (Tier-2), Vertex AI `gemini-embedding-2` & GenAI Eval, Google ADK, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Operations & Incident War Room (`ops-war-room`)**](ops-war-room/README.md) | Replaces 45–75 min swivel-chair triage with parallel multi-agent investigation (`90–100%` recall, `100%` citation provenance & prompt-injection defense on default **Gemini 4 Hydrogen** + full Gemini 4 / Claude Opus 5.5 ROI modeling), two-click lead approval, and atomic Cloud Workflows sagas | Cybersecurity SOC, Supply Chain O2C, Cloud SRE | Vertex AI Gemini 4 (`global`), Google ADK `2.15` (`ParallelAgent`), BigQuery, Cloud Workflows, Firestore, Model Armor, Vertex AI GenAI Eval, React 19, Cloud Run | Production Ready (`v0.6.1`) |
| [**Self-Correcting Agentic Lakehouse, BI & MLOps CT (`lakehouse-mlops`)**](lakehouse-mlops/README.md) | Replaces 2–5 day analytics queues and silently drifting churn models with a bounded 3-iteration ADK `LoopAgent` (`100%` SQL validity & `100%` anti-fan-out across 30 live Gemini 4 Hydrogen runs vs. `80%` / `66.7%` single-shot baseline at `$0.0087–$0.0129`/query), BigLake Parquet federation, native BQML (`AI.FORECAST`, `AI.KEY_DRIVERS`, `ML.EXPLAIN_PREDICT`), and fairness-gated CT | Retail & CPG, Telecom & B2B SaaS, Corporate FP&A | Vertex AI Gemini 4 (`global`), Google ADK `2.16` (`LoopAgent`), BigQuery, BigLake Parquet, BQML, Cloud Workflows, Firestore, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Omnichannel Support Deflection, Live Agent Assist & SOP Mastery Coach (`support-agent-assist`)**](support-agent-assist/README.md) | Unifies multimodal L1 ticket deflection (Gemini 4 Vision error/LED triage), split-screen SSE warm handoffs with two-click CRM wrap-up, and adaptive Socratic SOP coaching (`100%` routing accuracy, `100%` `[KB:...]` citation precision & `100%` policy safety across `30` live Gemini 4 Hydrogen runs vs. `46.7%`/`20%`/`80%` baseline; `0.919` vs `0.288` Vertex Eval composite at `$0.0089`/ticket) | B2B SaaS, Telecom & Utilities, Pharma & Healthcare Compliance | Vertex AI Gemini 4 Vision (`global`), `gemini-embedding-2`, Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Multimodal Packet, Claim & Policy Adjudication (`packet-adjudicator`)**](packet-adjudicator/README.md) | Automates back-office PDF/photo/audio adjudication (`$28` → `~$5.25` blended/case, `~81%` reduction) with clickable bounding-box citations (`100%` routing accuracy, `100%` `[POL:...]` citation precision, `100%` hidden-PDF injection & `allow_auto_denial=false` safety, `10.1` BBoxes/packet & `0.930` vs `0.377` Vertex Eval composite across `32` live Gemini 4 Hydrogen runs at `$0.0259`/packet) and an Active-Learning Golden JSONL → Vertex AI SFT flywheel | FinServ (Reg E/Z), Healthcare Prior Auth, P&C Auto FNOL, Trade & Logistics | Vertex AI Gemini 4 (`global`), Document AI Layout Parser, Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, Vertex AI SFT, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Live Field-Technician Visual Copilot & Safety Guardian (`live-field-copilot`)**](live-field-copilot/README.md) | Hands-free bidirectional voice + `1 FPS` camera guidance preventing `$450–$900` repeat truck rolls (`> 12×` ROI) with deterministic pure-Python OSHA/EPA LOTO hazard barge-in (`allow_unsafe_override=false`), `100%` hazard accuracy, `100%` citation precision & `100%` LOTO/sticker-injection safety (`0.953` vs `0.682` Vertex Eval composite across `24` live Gemini 4 Hydrogen runs at `$0.0104`/run), and two-click SHA-256 EHS sign-off | Manufacturing & Data Centers, Commercial HVAC & Energy, Telecom Field Service | Vertex AI Gemini Live API (`gemini-live-2.5-flash-native-audio`), Gemini 4 Vision (`global`), Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, React 19, Cloud Run WebSockets | Production Ready (`v0.6.0`) |
| [**Grounded Fleet, Home-Health & Field-Visit Optimizer (`maps-fleet-optimizer`)**](maps-fleet-optimizer/README.md) | Grounded multi-stop route optimization pairing **Gemini 4 Hydrogen** (`global`) with real Google Maps Platform places/hours/Routes v2 and a deterministic pure-Python constraint solver (`allow_constraint_violation=false`): **`100%`** state accuracy, **`100%`** `[CMS/FMCSA/FDA:...]` citation precision & **`100%`** safety compliance across `24` live runs vs. `75%`/`0%`/`75%` baseline; **`21.78 mi` (`26.8%`)** avg feasible mileage saved (`9.0` Maps cites/run) & **`0.906` vs `0.458`** (`+0.448`) Vertex Eval composite at `$0.00867` avg LLM cost/run | Home Healthcare, Last-Mile Cold-Chain & EV Fleet, Life Sciences & Pharma Field Reps | Vertex AI Gemini 4 (`global`), Google Maps Platform (Places API New, Routes API v2, Maps Grounding), Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Automated Visual Defect QC & Retail Shelf Analytics (`vision-qc-pipeline`)**](vision-qc-pipeline/README.md) | Automated visual defect localization and retail planogram auditing (`$5k–$25k` scrap avoided/batch) pairing **Gemini 4 Hydrogen** (`global`) with **Cloud Vision API v1**, a deterministic pre-LLM blur/brightness gate (`29–32 ms` & `$0.00000` on blocked frames), `allow_critical_auto_pass=false` QC gating, BQML `ARIMA_PLUS` SPC anomaly detection, and a Tier-2 Apache Beam / Dataflow Flex Template: **`100%`** state accuracy, **`100%`** citation precision & **`100%`** safety compliance across `24` live runs vs. `66.7%`/`0%`/`66.7%` baseline; **`0.8110`** mean BBox IoU & **`0.9844` vs `0.2708`** (`+0.7136`) Vertex Eval composite at `$0.005019` LLM + `$0.003750` Vision/run | Electronics & PCB Manufacturing, Retail & CPG Planogram, Construction & Structural QC | Vertex AI Gemini 4 (`global`), Cloud Vision API v1, Google ADK `2.17`, BigQuery Hybrid RRF + BQML `ARIMA_PLUS`, Pub/Sub, Firestore, Dataflow Flex (Tier-2), Cloud DLP, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |

---

## Standard Customer Deployment Contract

Every solution under `solutions/<slug>/` is designed to be **100% standalone-deployable** in any customer's Google Cloud project:

1. **Zero-Empty-State Dual Mode**: Ships with real-public-first industry packs (`scripts/seed_data.py`), deterministic offline `DEMO_MODE=replay` fixtures, and 1-click `DEMO_MODE=live` execution on Vertex AI.
2. **Two-Tier Terraform Footprint**:
   - **Tier 1 (Default — `< 15 min` deploy, `≈ $0–$3/mo` idle)**: Cloud Run (`min-instances=0`) + BigQuery / Firestore + Vertex AI Serverless APIs + dedicated least-privilege runtime SA (zero JSON keys).
   - **Tier 2 (`enable_enterprise_scale=true`)**: Optional production upgrade path for AlloyDB ScaNN, Spanner Graph, Vertex Vector Search, Cloud Healthcare FHIR, Dataflow, Cloud IAP, and Shared VPC / Private Service Connect.
3. **Built-In Trust, Eval & ROI**: Ships with Model Armor + Cloud DLP guardrails, self-service BYO-data `/ingest`, independent Vertex AI GenAI Evaluation, and Monthly GCP TCO estimation.
4. **Clean Lifecycle & Inventory**: Every solution applies consistent GCP resource labels and ships with `./scripts/deploy.sh`, `./scripts/inventory_resources.sh`, and `./scripts/teardown.sh` for transparent discovery and safe cleanup.

```bash
# Quickstart inside any published solution directory:
cd solutions/<slug>
cp .env.example .env           # Set GCP_PROJECT_ID and GCP_REGION only
./scripts/deploy.sh --dry-run  # Preview APIs, IAM, and Cloud Run/Terraform changes
./scripts/deploy.sh --yes      # Provision, seed sample data, and launch
```

---

## Maintainer Workflow & 3-Layer README Sync

Every push adding or updating code under `solutions/` keeps all three documentation layers synchronized and passes the automated hygiene gate:

1. **Solution-local README**: `solutions/<slug>/README.md` (problem, architecture, deploy commands, tests).
2. **Solutions hub README**: [`solutions/README.md`](README.md) (add/update row and link).
3. **Parent root README**: [`../README.md`](../README.md) (mirror updated solution link & status).
4. **Pre-push gate**: Run `./scripts/check_repo_hygiene.sh` from repo root.
