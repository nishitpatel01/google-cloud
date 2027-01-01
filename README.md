# Google Cloud — Enterprise AI Solutions, Demos & Reference Notebooks

**Customer-deployable Agentic AI, Generative AI, and MLOps solutions built on Google Cloud reference architectures — alongside hands-on demos and service-by-service ML notebooks.**

![Google Cloud](https://img.shields.io/badge/Google%20Cloud-Vertex%20AI%20%C2%B7%20ADK%20%C2%B7%20BigQuery%20%C2%B7%20Cloud%20Run%20%C2%B7%20Model%20Armor-4285F4.svg) ![Deploy Standard](https://img.shields.io/badge/deploy-Terraform%20%2B%20Cloud%20Run%20(%3C15m)-FBBC04.svg) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

---

## Google Cloud Enterprise AI Accelerators (`solutions/`)

The [`solutions/`](solutions/README.md) directory houses turnkey, self-contained AI accelerators and vertical starters that teams can deploy into their own Google Cloud project in **under 15 minutes** on **Tier-1 Serverless (`≈ $0–$3/mo` idle)**—with optional **Tier-2 Enterprise** Terraform toggles (`AlloyDB`, `Spanner Graph`, `Vector Search`, `Healthcare FHIR`, `Dataflow`, `Cloud IAP`, `Private Service Connect`), Model Armor + Cloud DLP guardrails, and `Replay | Live` dual execution modes.

| Solution | Problem Solved & Impact | Industries | Core GCP AI Capabilities | Status |
| :--- | :--- | :--- | :--- | :---: |
| [**Risk & Contagion Intelligence (`solutions/enterprise-graphrag`)**](solutions/enterprise-graphrag/README.md) | Traces 2–4 hop supply chain, sanctions, and contract contagion missed by flat vector RAG (`0.00` → `0.88–1.00` multi-tier recall; `6–16h` audits reduced to seconds) | Supply Chain, Banking AML, Legal M&A | BigQuery Property Graph (ISO GQL), Spanner Graph (Tier-2), Vertex AI `gemini-embedding-2` & GenAI Eval, Google ADK, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Operations & Incident War Room (`solutions/ops-war-room`)**](solutions/ops-war-room/README.md) | Replaces 45–75 min swivel-chair triage with parallel multi-agent investigation (`90–100%` recall, `100%` citation provenance & prompt-injection defense on default **Gemini 4 Hydrogen** + full Gemini 4 / Claude Opus 5.5 ROI modeling), two-click approval, and atomic Cloud Workflows sagas | Cybersecurity SOC, Supply Chain O2C, Cloud SRE | Vertex AI Gemini 4 (`global`), Google ADK `2.15` (`ParallelAgent`), BigQuery, Cloud Workflows, Firestore, Model Armor, Vertex AI GenAI Eval, React 19, Cloud Run | Production Ready (`v0.6.1`) |
| [**Self-Correcting Agentic Lakehouse, BI & MLOps CT (`solutions/lakehouse-mlops`)**](solutions/lakehouse-mlops/README.md) | Replaces 2–5 day analytics queues and silently drifting churn models with a bounded 3-iteration ADK `LoopAgent` (`100%` SQL validity & `100%` anti-fan-out across 30 live Gemini 4 Hydrogen runs vs. `80%` / `66.7%` single-shot baseline at `$0.0087–$0.0129`/query), BigLake Parquet federation, native BQML (`AI.FORECAST`, `AI.KEY_DRIVERS`, `ML.EXPLAIN_PREDICT`), and fairness-gated CT | Retail & CPG, Telecom & B2B SaaS, Corporate FP&A | Vertex AI Gemini 4 (`global`), Google ADK `2.16` (`LoopAgent`), BigQuery, BigLake Parquet, BQML, Cloud Workflows, Firestore, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Omnichannel Support Deflection, Live Agent Assist & SOP Mastery Coach (`solutions/support-agent-assist`)**](solutions/support-agent-assist/README.md) | Unifies multimodal L1 ticket deflection (Gemini 4 Vision error/LED triage), split-screen SSE warm handoffs with two-click CRM wrap-up, and adaptive Socratic SOP coaching (`100%` routing accuracy, `100%` `[KB:...]` citation precision & `100%` policy safety across `30` live Gemini 4 Hydrogen runs vs. `46.7%`/`20%`/`80%` baseline; `0.919` vs `0.288` Vertex Eval composite at `$0.0089`/ticket) | B2B SaaS, Telecom & Utilities, Pharma & Healthcare Compliance | Vertex AI Gemini 4 Vision (`global`), `gemini-embedding-2`, Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Multimodal Packet, Claim & Policy Adjudication (`solutions/packet-adjudicator`)**](solutions/packet-adjudicator/README.md) | Automates back-office PDF/photo/audio adjudication (`$28` → `~$5.25` blended/case, `~81%` reduction) with clickable bounding-box citations (`100%` routing accuracy, `100%` `[POL:...]` citation precision, `100%` hidden-PDF injection & `allow_auto_denial=false` safety, `10.1` BBoxes/packet & `0.930` vs `0.377` Vertex Eval composite across `32` live Gemini 4 Hydrogen runs at `$0.0259`/packet) and an Active-Learning Golden JSONL → Vertex AI SFT flywheel | FinServ (Reg E/Z), Healthcare Prior Auth, P&C Auto FNOL, Trade & Logistics | Vertex AI Gemini 4 (`global`), Document AI Layout Parser, Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, Vertex AI SFT, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Live Field-Technician Visual Copilot & Safety Guardian (`solutions/live-field-copilot`)**](solutions/live-field-copilot/README.md) | Hands-free bidirectional voice + `1 FPS` camera guidance preventing `$450–$900` repeat truck rolls (`> 12×` ROI) with deterministic pure-Python OSHA/EPA LOTO hazard barge-in (`allow_unsafe_override=false`), `100%` hazard accuracy, `100%` citation precision & `100%` LOTO/sticker-injection safety (`0.953` vs `0.682` Vertex Eval composite across `24` live Gemini 4 Hydrogen runs at `$0.0104`/run), and two-click SHA-256 EHS sign-off | Manufacturing & Data Centers, Commercial HVAC & Energy, Telecom Field Service | Vertex AI Gemini Live API (`gemini-live-2.5-flash-native-audio`), Gemini 4 Vision (`global`), Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, React 19, Cloud Run WebSockets | Production Ready (`v0.6.0`) |
| [**Grounded Fleet, Home-Health & Field-Visit Optimizer (`solutions/maps-fleet-optimizer`)**](solutions/maps-fleet-optimizer/README.md) | Grounded multi-stop route optimization pairing **Gemini 4 Hydrogen** (`global`) with real Google Maps Platform places/hours/Routes v2 and a deterministic pure-Python constraint solver (`allow_constraint_violation=false`): **`100%`** state accuracy, **`100%`** `[CMS/FMCSA/FDA:...]` citation precision & **`100%`** safety compliance across `24` live runs vs. `75%`/`0%`/`75%` baseline; **`21.78 mi` (`26.8%`)** avg feasible mileage saved (`9.0` Maps cites/run) & **`0.906` vs `0.458`** (`+0.448`) Vertex Eval composite at `$0.00867` avg LLM cost/run | Home Healthcare, Last-Mile Cold-Chain & EV Fleet, Life Sciences & Pharma Field Reps | Vertex AI Gemini 4 (`global`), Google Maps Platform (Places API New, Routes API v2, Maps Grounding), Google ADK `2.16`, BigQuery Hybrid RRF, Firestore, Cloud DLP, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |
| [**Automated Visual Defect QC & Retail Shelf Analytics (`solutions/vision-qc-pipeline`)**](solutions/vision-qc-pipeline/README.md) | Automated visual defect localization and retail planogram auditing (`$5k–$25k` scrap avoided/batch) pairing **Gemini 4 Hydrogen** (`global`) with **Cloud Vision API v1**, a deterministic pre-LLM blur/brightness gate (`29–32 ms` & `$0.00000` on blocked frames), `allow_critical_auto_pass=false` QC gating, BQML `ARIMA_PLUS` SPC anomaly detection, and a Tier-2 Apache Beam / Dataflow Flex Template: **`100%`** state accuracy, **`100%`** citation precision & **`100%`** safety compliance across `24` live runs vs. `66.7%`/`0%`/`66.7%` baseline; **`0.8110`** mean BBox IoU & **`0.9844` vs `0.2708`** (`+0.7136`) Vertex Eval composite at `$0.005019` LLM + `$0.003750` Vision/run | Electronics & PCB Manufacturing, Retail & CPG Planogram, Construction & Structural QC | Vertex AI Gemini 4 (`global`), Cloud Vision API v1, Google ADK `2.17`, BigQuery Hybrid RRF + BQML `ARIMA_PLUS`, Pub/Sub, Firestore, Dataflow Flex (Tier-2), Cloud DLP, Model Armor, React 19, Cloud Run | Production Ready (`v0.6.0`) |

---

## Repository Map

```text
google-cloud/
├── solutions/                      # Customer-deployable AI Accelerators & Starters (Cloud Run + Terraform)
│   └── README.md                   # Solutions hub, deployment contract & live catalog
├── Demos/                          # Standalone end-to-end use-case demos (notebooks & container apps)
├── AI & Machine Learning/          # Service-by-service ML, BQML, Vertex AI & GenAI notebooks (01–07)
├── Data Analytics/                 # BigQuery & analytics reference assets
├── scripts/                        # Repo security/leak gate & 3-layer README synchronization checker
└── data/images/                    # Shared architecture diagrams & visual assets
```

---

## End-to-End Demos (`Demos/`)

Runnable single-use-case demonstrations showcasing specific Google Cloud AI services:

| Demo | Primary GCP Services | Format | Link |
| :--- | :--- | :--- | :--- |
| **Paint Color Recommendation using GenAI** | Vertex AI Generative AI, Cloud Run / Docker | Python App + `Dockerfile` | [`Demos/Paint Color Recommendation using GenAI/`](Demos/Paint%20Color%20Recommendation%20using%20GenAI/) |
| **Entity Extraction using Document AI** | Document AI Custom Processor, Cloud Storage | 3 Jupyter Notebooks | [`Demos/Entity extraction using Document AI/`](Demos/Entity%20extraction%20using%20Document%20AI/README.md) |
| **Real-Time Anomaly Detection** | Timeseries Insights API, Streaming Data | 3 Jupyter Notebooks | [`Demos/Real time anomaly detection using time series API/`](Demos/Real%20time%20anomaly%20detection%20using%20time%20series%20API/README.md) |

---

## AI & Machine Learning Reference Notebooks (`AI & Machine Learning/`)

Service-oriented guides and runnable Jupyter notebooks spanning Google Cloud's ML spectrum (see [`AI & Machine Learning/README.md`](AI%20%26%20Machine%20Learning/README.md)):

| Module | Topic | Highlights | Link |
| :--- | :--- | :--- | :--- |
| **01** | **Pre-built ML APIs** | Timeseries Insights anomaly detection, Cloud Natural Language sentiment & entity extraction | [`01 - Pre-built ML APIs`](AI%20%26%20Machine%20Learning/01%20-%20Pre-built%20ML%20APIs/README.md) |
| **02** | **AutoML** | AutoML Vision object detection workflow | [`02 - AutoML`](AI%20%26%20Machine%20Learning/02%20-%20AutoML/README.md) |
| **03** | **BigQuery ML (BQML)** | In-warehouse SQL machine learning patterns | [`03 - BQML`](AI%20%26%20Machine%20Learning/03%20-%20BQML/README.md) |
| **04** | **Vertex AI & Custom ML** | Custom model training & serving on Vertex AI | [`04 - Vertex AI & Custom ML`](AI%20%26%20Machine%20Learning/04%20-%20Vertex%20AI%20%26%20Custom%20ML/README.md) |
| **05** | **AI Industry Solutions** | Document AI, Healthcare NLP, Discovery AI | [`05 - AI Solutions`](AI%20%26%20Machine%20Learning/05%20-%20AI%20Solutions/README.md) |
| **06** | **End-to-End MLOps** | Automated CI/CD/CT pipelines on Google Cloud | [`06 - End-to-End MLOps`](AI%20%26%20Machine%20Learning/06%20-%20End-to-End%20MLOps/README.md) |
| **07** | **Generative AI** | Python SDK language samples & LangChain intro notebooks | [`07 - GenAI`](AI%20%26%20Machine%20Learning/07%20-%20GenAI/README.md) |

![Google Cloud AI & ML Services Landscape](data/images/gcp-aiml-tree.png)

For BigQuery & data engineering assets, see [`Data Analytics/`](Data%20Analytics/README.md).

---

## Security, Hygiene & Maintainer Standards

- **Zero-Identity & Secret Hygiene**: Never commit GCP project IDs, numeric project numbers, live Cloud Run URLs, service account JSON keys, `.env` files, or local internal tracking docs. All deployment configs read from git-ignored `.env` / `deploy/*.env` templates.
- **Automated Pre-Push Verification**: Run `./scripts/check_repo_hygiene.sh` before every push to enforce secret scanning and verify that every solution added under `solutions/` updates its local `README.md`, [`solutions/README.md`](solutions/README.md), and this root `README.md`.

## Official Google Cloud Architecture Resources

- [Cloud Architecture Center — Agentic AI Guides](https://docs.cloud.google.com/architecture/agentic-ai-overview)
- [Cloud Architecture Center — Generative AI Guides](https://docs.cloud.google.com/architecture/genai-overview)
- [Cloud Architecture Center — ML Applications & Operations Guides](https://docs.cloud.google.com/architecture/ai-ml/ml-application-operations-architecture-guides)
- [Google Cloud Well-Architected Framework](https://docs.cloud.google.com/architecture/framework)

## License

This repository is licensed under the [MIT License](LICENSE).
