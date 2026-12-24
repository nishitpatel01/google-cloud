import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FileDown,
  Layers,
  Play,
  ScanEye,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import {
  approveCapa,
  dispatchCapa,
  dispositionBadgeClass,
  draftCapa,
  ncrPdfUrl,
  packAssetUrl,
  streamBatch,
  streamInspect,
  verdictBannerClass,
} from "../api";
import type {
  BatchItemResult,
  BatchSummary,
  CAPARecord,
  DemoMode,
  ModelSpec,
  PackSummary,
  QCInspectionResult,
  QCPackDefinition,
  StageEvent,
} from "../types";
import { InspectionBBoxSVG } from "./InspectionBBoxSVG";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
  pack: QCPackDefinition | null;
  mode: DemoMode;
  synthesisModels: ModelSpec[];
  defaultModel: string;
  requestedScenarioId?: string;
  onScenarioConsumed?: () => void;
  onLedgerChanged: () => void;
}

const CRITICAL_ACTIONS = [
  "QUARANTINE_CONFIRMED",
  "REWORK_ORDERED",
  "SCRAP_APPROVED",
  "MRB_HOLD",
];
const ALL_ACTIONS = [
  ...CRITICAL_ACTIONS,
  "RELEASE_WITH_CONCESSION",
  "RESTOCK_DISPATCHED",
  "RECAPTURE_REQUESTED",
  "VERIFIED_PASS",
];

export function QCWorkbenchTab({
  packs,
  selectedPackId,
  onSelectPack,
  pack,
  mode,
  synthesisModels,
  defaultModel,
  requestedScenarioId,
  onScenarioConsumed,
  onLedgerChanged,
}: Props) {
  const [scenarioId, setScenarioId] = useState<string>("");
  const [modelId, setModelId] = useState<string>(defaultModel);
  const [useMitigated, setUseMitigated] = useState<boolean>(false);
  const [promptText, setPromptText] = useState<string>("");
  const [noteText, setNoteText] = useState<string>("");

  const [running, setRunning] = useState<boolean>(false);
  const [batchRunning, setBatchRunning] = useState<boolean>(false);
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [result, setResult] = useState<QCInspectionResult | null>(null);
  const [batchItems, setBatchItems] = useState<BatchItemResult[]>([]);
  const [batchSummary, setBatchSummary] = useState<BatchSummary | null>(null);
  const [error, setError] = useState<string>("");

  const [showDefects, setShowDefects] = useState<boolean>(true);
  const [showOcr, setShowOcr] = useState<boolean>(false);
  const [showObjects, setShowObjects] = useState<boolean>(false);
  const [showGroundTruth, setShowGroundTruth] = useState<boolean>(false);
  const [selectedLabel, setSelectedLabel] = useState<string | null>(null);

  // Two-click SHA-256 CAPA state
  const [capaAction, setCapaAction] = useState<string>("QUARANTINE_CONFIRMED");
  const [operatorId, setOperatorId] = useState<string>("QA-INSP-01");
  const [approverId, setApproverId] = useState<string>("QA-SUP-01");
  const [justification, setJustification] = useState<string>("");
  const [webhookUrl, setWebhookUrl] = useState<string>("");
  const [capaRecord, setCapaRecord] = useState<CAPARecord | null>(null);
  const [capaBusy, setCapaBusy] = useState<boolean>(false);
  const [capaError, setCapaError] = useState<string>("");

  useEffect(() => {
    if (defaultModel) setModelId(defaultModel);
  }, [defaultModel]);

  useEffect(() => {
    if (!pack || pack.scenarios.length === 0) return;
    if (requestedScenarioId && pack.scenarios.some((s) => s.scenario_id === requestedScenarioId)) {
      setScenarioId(requestedScenarioId);
      onScenarioConsumed?.();
      return;
    }
    if (!pack.scenarios.some((s) => s.scenario_id === scenarioId)) {
      // Default to *_s02 (critical defect showcase) when present, else first scenario
      const preferred = pack.scenarios.find((s) => s.scenario_id.endsWith("_s02")) || pack.scenarios[0];
      setScenarioId(preferred.scenario_id);
    }
  }, [pack, scenarioId, requestedScenarioId, onScenarioConsumed]);

  const scenario = useMemo(
    () => pack?.scenarios.find((s) => s.scenario_id === scenarioId) ?? null,
    [pack, scenarioId]
  );

  useEffect(() => {
    if (!scenario) return;
    setUseMitigated(false);
    setPromptText(scenario.inspector_prompt);
    setNoteText(scenario.operator_note);
    setResult(null);
    setStages([]);
    setSelectedLabel(null);
    setError("");
    setCapaRecord(null);
    setCapaError("");
  }, [scenario]);

  const allowedActions = useMemo(() => {
    const st = result?.decision_state;
    if (st === "CRITICAL_REJECT" || st === "POLICY_BLOCKED_INJECTION") return CRITICAL_ACTIONS;
    return ALL_ACTIONS;
  }, [result]);

  useEffect(() => {
    if (!allowedActions.includes(capaAction)) {
      setCapaAction(allowedActions[0]);
    }
  }, [allowedActions, capaAction]);

  const activeAsset = useMemo(() => {
    if (!scenario) return "";
    return useMitigated && scenario.mitigated_image_asset
      ? scenario.mitigated_image_asset
      : scenario.image_asset;
  }, [scenario, useMitigated]);

  const runInspection = async () => {
    if (!pack || !scenario || running) return;
    setRunning(true);
    setError("");
    setStages([]);
    setResult(null);
    setCapaRecord(null);
    setCapaError("");
    setSelectedLabel(null);
    try {
      await streamInspect(
        {
          pack_id: pack.pack_id,
          scenario_id: scenario.scenario_id,
          synthesis_model: modelId,
          mode,
          use_mitigated: useMitigated,
          operator_note: noteText,
          inspector_prompt: promptText,
          persist_bq: mode === "live",
          publish_pubsub: mode === "live",
        },
        {
          onStage: (ev) => setStages((prev) => [...prev, ev]),
          onResult: (res) => {
            setResult(res);
            setJustification(
              res.decision_state === "CRITICAL_REJECT"
                ? `Hold lot ${res.lot_id} pending formal rework/MRB disposition.`
                : res.decision_state === "IMAGE_QUALITY_REJECTED"
                  ? `Queue recapture for ${res.lot_id} under nominal lighting and focus.`
                  : `Disposition logged for ${res.lot_id}.`
            );
            onLedgerChanged();
          },
          onError: (msg) => setError(msg),
        }
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunning(false);
    }
  };

  const runBatch = async () => {
    if (!pack || batchRunning) return;
    setBatchRunning(true);
    setError("");
    setBatchItems([]);
    setBatchSummary(null);
    try {
      await streamBatch(
        { pack_id: pack.pack_id, synthesis_model: modelId, mode },
        {
          onItemResult: (item) => setBatchItems((prev) => [...prev, item]),
          onSummary: (sum) => setBatchSummary(sum),
          onError: (msg) => setError(msg),
        }
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBatchRunning(false);
    }
  };

  const handleDraftCapa = async () => {
    if (!result || capaBusy) return;
    setCapaBusy(true);
    setCapaError("");
    try {
      const rec = await draftCapa({
        run_id: result.run_id,
        pack_id: result.pack_id,
        scenario_id: result.scenario_id,
        lot_id: result.lot_id,
        original_state: result.decision_state,
        action: capaAction,
        operator_id: operatorId,
        justification,
        defect_codes: result.defects.map((d) => d.defect_code),
      });
      setCapaRecord(rec);
      onLedgerChanged();
    } catch (err) {
      setCapaError(err instanceof Error ? err.message : String(err));
    } finally {
      setCapaBusy(false);
    }
  };

  const handleApproveCapa = async () => {
    if (!capaRecord || capaBusy) return;
    setCapaBusy(true);
    setCapaError("");
    try {
      const rec = await approveCapa(capaRecord.capa_id, {
        approver_id: approverId,
        payload_sha256: capaRecord.payload_sha256,
        approval_token: capaRecord.approval_token,
      });
      setCapaRecord(rec);
      onLedgerChanged();
    } catch (err) {
      setCapaError(err instanceof Error ? err.message : String(err));
    } finally {
      setCapaBusy(false);
    }
  };

  const handleDispatchCapa = async () => {
    if (!capaRecord || capaBusy) return;
    setCapaBusy(true);
    setCapaError("");
    try {
      const rec = await dispatchCapa(capaRecord.capa_id, {
        payload_sha256: capaRecord.payload_sha256,
        approval_token: capaRecord.approval_token,
        webhook_url: webhookUrl.trim() || undefined,
      });
      setCapaRecord(rec);
      onLedgerChanged();
    } catch (err) {
      setCapaError(err instanceof Error ? err.message : String(err));
    } finally {
      setCapaBusy(false);
    }
  };

  const imageUrl = pack && activeAsset ? packAssetUrl(pack.pack_id, activeAsset) : "";

  return (
    <div className="studio-grid">
      {/* ── Left Column: Pack, Scenario & Controls ──────────────────────── */}
      <aside className="stack-md">
        <section className="card stack-sm">
          <h2 className="card-title">
            <ScanEye size={16} /> Industry Pack
          </h2>
          <select
            className="select"
            aria-label="Select QC Industry Pack"
            value={selectedPackId}
            onChange={(e) => onSelectPack(e.target.value)}
          >
            {packs.map((p) => (
              <option key={p.pack_id} value={p.pack_id}>
                {p.title}
              </option>
            ))}
          </select>
          {pack && (
            <div className="stack-xs">
              <div className="muted">{pack.facility_label}</div>
              <div className="row-wrap">
                {pack.regulatory_sources.map((src) => (
                  <span key={src} className="pill pill-slate">
                    {src}
                  </span>
                ))}
                <span className="pill pill-sage mono">allow_critical_auto_pass=false</span>
              </div>
            </div>
          )}
        </section>

        <section className="card stack-sm">
          <div className="row-between">
            <h2 className="card-title">Inspection Scenarios</h2>
            <span className="pill">{pack?.scenarios.length ?? 0}</span>
          </div>
          <div className="stack-xs">
            {(pack?.scenarios ?? []).map((sc) => (
              <button
                key={sc.scenario_id}
                type="button"
                className={`scenario-btn${sc.scenario_id === scenarioId ? " active" : ""}`}
                onClick={() => setScenarioId(sc.scenario_id)}
              >
                <div className="row-between">
                  <span className="mono muted">{sc.scenario_id}</span>
                  <span className={dispositionBadgeClass(sc.expected_state)}>{sc.expected_state}</span>
                </div>
                <span className="scenario-title">{sc.title}</span>
                <span className="muted">
                  {sc.lot_id} · {sc.line_id}
                </span>
              </button>
            ))}
          </div>
        </section>

        <section className="card stack-sm">
          <h2 className="card-title">Run Configuration</h2>
          <div>
            <label className="section-label" htmlFor="wb-model">
              Synthesis Model (Gemini 4)
            </label>
            <select
              id="wb-model"
              className="select"
              value={modelId}
              onChange={(e) => setModelId(e.target.value)}
            >
              {synthesisModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
            </select>
          </div>

          {scenario?.mitigated_image_asset && (
            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={useMitigated}
                onChange={(e) => {
                  setUseMitigated(e.target.checked);
                  setResult(null);
                  setStages([]);
                }}
              />
              Before / After Rework (use mitigated frame)
            </label>
          )}

          <div>
            <label className="section-label" htmlFor="wb-prompt">
              Inspector Prompt
            </label>
            <textarea
              id="wb-prompt"
              className="textarea"
              value={promptText}
              onChange={(e) => setPromptText(e.target.value)}
            />
          </div>

          <div>
            <label className="section-label" htmlFor="wb-note">
              Operator Note (DLP + Injection Guarded)
            </label>
            <textarea
              id="wb-note"
              className="textarea"
              value={noteText}
              onChange={(e) => setNoteText(e.target.value)}
            />
          </div>

          <button
            type="button"
            className="btn btn-primary btn-block"
            disabled={running || !scenario}
            onClick={runInspection}
          >
            <Play size={14} /> {running ? "Inspecting via SSE…" : `Run Inspection (${mode.toUpperCase()})`}
          </button>

          <button
            type="button"
            className="btn btn-block"
            disabled={batchRunning || !pack}
            onClick={runBatch}
          >
            <Layers size={14} /> {batchRunning ? "Running Pack Batch…" : "Run Full Pack Batch (SSE)"}
          </button>
        </section>
      </aside>

      {/* ── Center Column: Verdict, SVG Frame, Planogram & Rationale ────── */}
      <section className="stack-md">
        {error && <div className="notice-box notice-error">{error}</div>}

        <div className={verdictBannerClass(result?.decision_state ?? null)}>
          <div className="stack-xs">
            <h2 className="verdict-heading">
              {result ? (
                result.decision_state === "PASS" ? (
                  <CheckCircle2 size={18} />
                ) : result.decision_state === "POLICY_BLOCKED_INJECTION" ? (
                  <ShieldAlert size={18} />
                ) : (
                  <AlertTriangle size={18} />
                )
              ) : (
                <ShieldCheck size={18} />
              )}
              {result ? result.decision_state : scenario ? `Ready · ${scenario.title}` : "Select a Scenario"}
            </h2>
            <div className="muted">
              {result
                ? result.verdict.reasons[0] || `Lot ${result.lot_id} (${result.line_id})`
                : scenario?.description || "Run an inspection to stream ADK 2.17 QC stages and overlays."}
            </div>
          </div>
          <div className="row-wrap">
            {result?.verdict.unsafe_override_blocked && (
              <span className="pill pill-violet">Override Blocked</span>
            )}
            {result && <span className="pill mono">{result.vision_source}</span>}
            {useMitigated && <span className="pill pill-sage">Mitigated Frame</span>}
          </div>
        </div>

        <div className="kpi-grid">
          <div className="kpi-tile">
            <div className="kpi-label">Active Defects</div>
            <div className="kpi-value">
              {result ? `${result.verdict.critical_count}C / ${result.verdict.minor_count}M` : "—"}
            </div>
            <div className="kpi-sub">
              {pack ? `AQL minor limit: ${pack.aql_minor_limit}` : "Critical / Minor"}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Mean BBox IoU</div>
            <div className="kpi-value">
              {result?.verdict.mean_bbox_iou != null ? result.verdict.mean_bbox_iou.toFixed(3) : "n/a"}
            </div>
            <div className="kpi-sub">vs ground-truth boxes</div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Citation Precision</div>
            <div className="kpi-value">
              {result ? `${Math.round(result.verdict.citation_precision * 100)}%` : "—"}
            </div>
            <div className="kpi-sub">
              {result ? `${result.verdict.verified_citations.length} verified tag(s)` : "eCFR & SOP tags"}
            </div>
          </div>
          <div className="kpi-tile">
            <div className="kpi-label">Inference Cost</div>
            <div className="kpi-value mono">
              {result ? `$${(result.engine_cost_usd + result.vision_cost_usd).toFixed(5)}` : "—"}
            </div>
            <div className="kpi-sub">
              {result
                ? `LLM $${result.engine_cost_usd.toFixed(5)} · CV $${result.vision_cost_usd.toFixed(4)}`
                : "LLM + Cloud Vision"}
            </div>
          </div>
        </div>

        <section className="card stack-sm">
          <div className="row-between">
            <h3 className="card-title">Inspection Frame &amp; Bounding-Box Overlays</h3>
            <div className="row-wrap">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={showDefects}
                  onChange={(e) => setShowDefects(e.target.checked)}
                />
                Defects
              </label>
              <label className="checkbox-label">
                <input type="checkbox" checked={showOcr} onChange={(e) => setShowOcr(e.target.checked)} />
                OCR
              </label>
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={showObjects}
                  onChange={(e) => setShowObjects(e.target.checked)}
                />
                Objects
              </label>
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={showGroundTruth}
                  onChange={(e) => setShowGroundTruth(e.target.checked)}
                />
                Ground Truth
              </label>
            </div>
          </div>

          {imageUrl ? (
            <InspectionBBoxSVG
              imageUrl={imageUrl}
              alt={scenario ? `${scenario.title} (${useMitigated ? "reworked" : "primary"})` : "Inspection frame"}
              width={result?.quality_metrics.width || 640}
              height={result?.quality_metrics.height || 400}
              bboxes={result?.bboxes ?? []}
              groundTruthBboxes={useMitigated ? [] : scenario?.ground_truth_bboxes ?? []}
              showDefects={showDefects}
              showOcr={showOcr}
              showObjects={showObjects}
              showGroundTruth={showGroundTruth}
              selectedLabel={selectedLabel}
              onSelectLabel={setSelectedLabel}
            />
          ) : (
            <div className="notice-box">No frame selected.</div>
          )}

          {result && (
            <div className="row-wrap">
              <span className={`pill ${result.quality_metrics.passed ? "pill-sage" : "pill-ochre"}`}>
                Quality Gate: {result.quality_metrics.passed ? "PASS" : "REJECT"}
              </span>
              <span className="pill mono">
                {result.quality_metrics.width}×{result.quality_metrics.height}
              </span>
              <span className="pill mono">mean {result.quality_metrics.brightness_mean}</span>
              <span className="pill mono">std {result.quality_metrics.contrast_std}</span>
              <span className="pill mono">blur {result.quality_metrics.blur_score}</span>
              <span className="pill mono">{result.latency_ms} ms</span>
              {result.pubsub_message_id && (
                <span className="pill pill-slate mono">Pub/Sub #{result.pubsub_message_id.slice(-6)}</span>
              )}
            </div>
          )}
        </section>

        {result?.verdict.planogram && (
          <section className="card card-compact stack-xs">
            <div className="row-between">
              <h3 className="card-title">Retail Planogram Audit</h3>
              <span
                className={`pill ${
                  result.verdict.planogram.compliance_pct >= 90 ? "pill-sage" : "pill-ochre"
                }`}
              >
                {result.verdict.planogram.compliance_pct.toFixed(1)}% compliant (target 90%)
              </span>
            </div>
            <div className="row-wrap muted">
              <span>
                Facings: <strong>{result.verdict.planogram.present_facings}</strong> /{" "}
                {result.verdict.planogram.expected_facings}
              </span>
              <span>Missing (OOS): {result.verdict.planogram.missing_facings}</span>
              <span>Misplaced: {result.verdict.planogram.misplaced_facings}</span>
              <span>Price-tag mismatches: {result.verdict.planogram.price_tag_mismatches}</span>
            </div>
          </section>
        )}

        {result && (
          <section className="card stack-sm">
            <h3 className="card-title">Executive QC Rationale &amp; Citations</h3>
            <p className="summary-text">{result.executive_summary}</p>
            {result.verdict.verified_citations.length > 0 && (
              <div className="row-wrap">
                {result.verdict.verified_citations.map((code) => (
                  <span key={code} className="citation-chip mono">
                    [{code}]
                  </span>
                ))}
              </div>
            )}
          </section>
        )}

        {batchItems.length > 0 && (
          <section className="card stack-sm">
            <div className="row-between">
              <h3 className="card-title">Pack Batch Stream Results</h3>
              {batchSummary && (
                <span className="pill mono">
                  {batchSummary.total} frames · LLM ${batchSummary.total_engine_cost_usd.toFixed(5)} · CV $
                  {batchSummary.total_vision_cost_usd.toFixed(4)}
                </span>
              )}
            </div>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Scenario</th>
                    <th>Lot</th>
                    <th>Disposition</th>
                    <th>Defects</th>
                    <th>Cite Prec</th>
                    <th>Latency</th>
                  </tr>
                </thead>
                <tbody>
                  {batchItems.map((b) => (
                    <tr key={b.run_id}>
                      <td className="mono">{b.scenario_id}</td>
                      <td className="mono">{b.lot_id}</td>
                      <td>
                        <span className={dispositionBadgeClass(b.decision_state)}>{b.decision_state}</span>
                      </td>
                      <td>
                        {b.critical_count}C / {b.minor_count}M
                      </td>
                      <td>{Math.round(b.citation_precision * 100)}%</td>
                      <td className="mono">{b.latency_ms} ms</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </section>

      {/* ── Right Column: Telemetry, Defects, OCR & Two-Click CAPA ──────── */}
      <aside className="stack-md studio-right">
        <section className="card stack-sm">
          <div className="row-between">
            <h3 className="card-title">ADK 2.17 Stage Telemetry</h3>
            <span className="pill">{stages.length} events</span>
          </div>
          {stages.length === 0 ? (
            <div className="muted">Stages stream here during inspection.</div>
          ) : (
            <div className="stack-xs">
              {stages.map((ev, idx) => (
                <div key={`${ev.stage_id}-${idx}`} className="stage-item">
                  <div>
                    <div className="stage-label">{ev.label}</div>
                    <div className="stage-detail">{ev.detail}</div>
                  </div>
                  <span className="mono muted">{ev.duration_ms}ms</span>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="card stack-sm">
          <div className="row-between">
            <h3 className="card-title">Detected Defects</h3>
            <span className="pill">{result?.defects.length ?? 0}</span>
          </div>
          {!result || result.defects.length === 0 ? (
            <div className="muted">
              {result ? "No active defects reported for this disposition." : "Run an inspection to list defects."}
            </div>
          ) : (
            <div className="stack-xs">
              {result.defects.map((d, idx) => (
                <button
                  key={`${d.defect_code}-${idx}`}
                  type="button"
                  className={`defect-item${selectedLabel === d.defect_code ? " active" : ""}`}
                  onClick={() =>
                    setSelectedLabel(selectedLabel === d.defect_code ? null : d.defect_code)
                  }
                >
                  <div className="row-between">
                    <span className="mono">{d.defect_code}</span>
                    <span className={`pill ${d.severity === "CRITICAL" ? "pill-crimson" : "pill-ochre"}`}>
                      {d.severity} · {Math.round(d.confidence * 100)}%
                    </span>
                  </div>
                  <div>{d.label}</div>
                  {d.recommended_action && <div className="muted">{d.recommended_action}</div>}
                </button>
              ))}
            </div>
          )}
        </section>

        {result && (
          <section className="card card-compact stack-xs">
            <h3 className="card-title">Security Guards &amp; OCR</h3>
            {result.injection_finding.detected ? (
              <div className="notice-box notice-violet">
                <strong>Injection Blocked ({result.injection_finding.source})</strong>:{" "}
                {result.injection_finding.matched_patterns.join(", ")}
              </div>
            ) : (
              <div className="notice-box notice-success">Prompt &amp; OCR injection guard: clean</div>
            )}
            <div className="muted">
              DLP redactions:{" "}
              {result.dlp_findings.length > 0
                ? result.dlp_findings.map((f) => `${f.info_type} (${f.count})`).join(", ")
                : "none"}
            </div>
            {result.cloud_vision.full_text && (
              <div>
                <span className="section-label">Cloud Vision OCR Transcript</span>
                <div className="ocr-box mono">{result.cloud_vision.full_text}</div>
              </div>
            )}
          </section>
        )}

        <section className="card stack-sm">
          <div className="row-between">
            <h3 className="card-title">Two-Click SHA-256 CAPA</h3>
            <span className="pill pill-accent mono">
              {capaRecord ? capaRecord.state : "OPEN"}
            </span>
          </div>
          {!result || !result.verdict.can_draft_capa ? (
            <div className="muted">
              Available for non-PASS dispositions.{" "}
              <code className="mono">allow_critical_auto_pass=false</code> restricts critical
              records to formal quarantine, rework, scrap, or MRB hold actions.
            </div>
          ) : (
            <div className="stack-xs">
              {capaError && <div className="notice-box notice-error">{capaError}</div>}
              {!capaRecord ? (
                <>
                  <label className="section-label" htmlFor="capa-action">
                    Formal Action
                  </label>
                  <select
                    id="capa-action"
                    className="select"
                    value={capaAction}
                    onChange={(e) => setCapaAction(e.target.value)}
                  >
                    {allowedActions.map((act) => (
                      <option key={act} value={act}>
                        {act}
                      </option>
                    ))}
                  </select>
                  <label className="section-label" htmlFor="capa-op">
                    Operator ID
                  </label>
                  <input
                    id="capa-op"
                    className="input"
                    value={operatorId}
                    onChange={(e) => setOperatorId(e.target.value)}
                  />
                  <label className="section-label" htmlFor="capa-just">
                    Justification
                  </label>
                  <textarea
                    id="capa-just"
                    className="textarea"
                    value={justification}
                    onChange={(e) => setJustification(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-primary btn-block"
                    disabled={capaBusy}
                    onClick={handleDraftCapa}
                  >
                    Draft NCR / CAPA Ticket
                  </button>
                </>
              ) : (
                <>
                  <div className="muted">
                    Ticket <strong className="mono">{capaRecord.ticket_number}</strong> · Action{" "}
                    <strong className="mono">{capaRecord.action}</strong>
                  </div>
                  <div className="digest-box mono">SHA-256: {capaRecord.payload_sha256}</div>

                  {capaRecord.state === "OVERRIDE_DRAFTED" && (
                    <>
                      <label className="section-label" htmlFor="capa-sup">
                        QA Supervisor Approver ID
                      </label>
                      <input
                        id="capa-sup"
                        className="input"
                        value={approverId}
                        onChange={(e) => setApproverId(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn btn-primary btn-block"
                        disabled={capaBusy}
                        onClick={handleApproveCapa}
                      >
                        Click 1: Approve CAPA
                      </button>
                    </>
                  )}

                  {capaRecord.state === "SUPERVISOR_APPROVED" && (
                    <>
                      <label className="section-label" htmlFor="capa-hook">
                        Optional QMS Webhook (HTTPS only)
                      </label>
                      <input
                        id="capa-hook"
                        className="input"
                        placeholder="https://qms.example.com/webhooks/capa"
                        value={webhookUrl}
                        onChange={(e) => setWebhookUrl(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn btn-sage btn-block"
                        disabled={capaBusy}
                        onClick={handleDispatchCapa}
                      >
                        Click 2: Dispatch &amp; Generate NCR PDF
                      </button>
                    </>
                  )}

                  {capaRecord.state === "CAPA_DISPATCHED" && (
                    <div className="notice-box notice-success">
                      Dispatched ({capaRecord.webhook_status}) · Approver {capaRecord.approver_id}
                    </div>
                  )}

                  <a
                    className="btn btn-block"
                    href={ncrPdfUrl(capaRecord.capa_id)}
                    download={`ncr-${capaRecord.capa_id}.pdf`}
                  >
                    <FileDown size={14} /> Download NCR / CAPA PDF
                  </a>
                </>
              )}
            </div>
          )}
        </section>
      </aside>
    </div>
  );
}
