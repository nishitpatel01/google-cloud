import { useEffect, useState } from "react";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  FileSearch,
  FileText,
  Lock,
  Play,
  ShieldAlert,
  ShieldCheck,
  Volume2,
} from "lucide-react";
import {
  approveHITLDecision,
  editHITLDecision,
  finalizeHITLDecision,
  streamAdjudicate,
} from "../api";
import type {
  AdjudicationRunResult,
  ExecutionMode,
  HITLDecisionRecord,
  ModelSpec,
  NormalizedBBox,
  PackSummary,
  StageEvent,
} from "../types";
import { BBoxDocumentViewerSVG } from "./BBoxDocumentViewerSVG";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
  selectedCaseId: string;
  onSelectCase: (caseId: string) => void;
  selectedUploadId: string;
  onClearUploadId: () => void;
  mode: ExecutionMode;
  models: ModelSpec[];
  synthesisModel: string;
  onSelectSynthesisModel: (modelId: string) => void;
  onGoldenAdded: () => void;
}

type MediaView = "document" | "photo" | "audio" | "dlp";

function stateBadgeClass(state: string): string {
  if (state === "AUTO_DRAFT_APPROVED") return "badge badge-sage";
  if (state === "POLICY_BLOCKED_INJECTION") return "badge badge-crimson";
  if (state === "MISSING_INFO_REQUESTED") return "badge badge-slate";
  return "badge badge-ochre";
}

function gateBannerClass(state: string): string {
  if (state === "AUTO_DRAFT_APPROVED") return "gate-banner gate-auto";
  if (state === "POLICY_BLOCKED_INJECTION") return "gate-banner gate-blocked";
  if (state === "MISSING_INFO_REQUESTED") return "gate-banner gate-missing";
  return "gate-banner gate-hitl";
}

function critBadgeClass(status: string): string {
  if (status === "MET") return "badge badge-sage";
  if (status === "CONTRADICTION") return "badge badge-crimson";
  if (status === "NOT_MET") return "badge badge-ochre";
  return "badge badge-slate";
}

export function WorkbenchTab({
  packs,
  selectedPackId,
  onSelectPack,
  selectedCaseId,
  onSelectCase,
  selectedUploadId,
  onClearUploadId,
  mode,
  models,
  synthesisModel,
  onSelectSynthesisModel,
  onGoldenAdded,
}: Props) {
  const activePack = packs.find((p) => p.pack_id === selectedPackId) ?? packs[0];
  const activeCase =
    activePack?.cases.find((c) => c.case_id === selectedCaseId) ?? activePack?.cases[0];

  const [resultsByKey, setResultsByKey] = useState<Record<string, AdjudicationRunResult>>({});
  const [hitlByKey, setHitlByKey] = useState<Record<string, HITLDecisionRecord>>({});
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [mediaView, setMediaView] = useState<MediaView>("document");
  const [selectedBBoxId, setSelectedBBoxId] = useState<string | null>(null);
  const [selectedCriterionId, setSelectedCriterionId] = useState<string | null>(null);

  // Two-Click Reviewer Sign-Off editable state
  const [disposition, setDisposition] = useState("APPROVE_DRAFT");
  const [reviewerName, setReviewerName] = useState("lead.reviewer@enterprise.example");
  const [reviewerNotes, setReviewerNotes] = useState("");
  const [correctionFieldText, setCorrectionFieldText] = useState('{"verified_clause": "confirmed"}');
  const [addToGolden, setAddToGolden] = useState(true);
  const [hitlBusy, setHitlBusy] = useState(false);
  const [hitlFeedback, setHitlFeedback] = useState("");

  const runKey = `${selectedPackId}::${selectedUploadId || selectedCaseId}`;
  const currentResult = resultsByKey[runKey] ?? null;
  const currentHitl = hitlByKey[runKey] ?? null;

  // Auto-run Replay on initial pack/case load so workbench is never empty
  useEffect(() => {
    if (!activePack || (!activeCase && !selectedUploadId)) return;
    if (resultsByKey[runKey]) {
      const existing = resultsByKey[runKey];
      setSelectedBBoxId(existing.bboxes[0]?.bbox_id ?? null);
      return;
    }
    void handleRunAdjudication();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runKey, activePack?.pack_id]);

  async function handleRunAdjudication() {
    if (!activePack) return;
    const cid = selectedUploadId || activeCase?.case_id || "";
    if (!cid) return;
    setRunning(true);
    setError("");
    setHitlFeedback("");
    setStages([]);
    try {
      const completed = await streamAdjudicate(
        {
          pack_id: activePack.pack_id,
          case_id: cid,
          synthesis_model: synthesisModel,
          mode,
          upload_id: selectedUploadId || undefined,
        },
        (ev) => {
          setStages((prev) => {
            const idx = prev.findIndex((s) => s.stage_id === ev.stage_id);
            if (idx >= 0) {
              const copy = [...prev];
              copy[idx] = ev;
              return copy;
            }
            return [...prev, ev];
          });
        }
      );
      setResultsByKey((prev) => ({ ...prev, [runKey]: completed.result }));
      setHitlByKey((prev) => ({ ...prev, [runKey]: completed.hitl_decision }));
      setDisposition(completed.hitl_decision.reviewer_disposition);
      setReviewerNotes(
        `Verified ${completed.result.decision_state} on ${completed.result.case_id} (${completed.result.policy_gate.valid_policy_citations.join(", ") || "policy gate"}).`
      );
      const firstFlagged =
        completed.result.bboxes.find((b) => b.severity === "injection" || b.severity === "contradiction") ??
        completed.result.bboxes[0] ??
        null;
      setSelectedBBoxId(firstFlagged?.bbox_id ?? null);
      setMediaView("document");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Adjudication failed");
    } finally {
      setRunning(false);
    }
  }

  async function handleSaveEdits() {
    if (!currentHitl) return;
    setHitlBusy(true);
    setHitlFeedback("");
    setError("");
    try {
      let parsedFields: Record<string, unknown> = {};
      try {
        parsedFields = JSON.parse(correctionFieldText || "{}") as Record<string, unknown>;
      } catch {
        parsedFields = { raw_note: correctionFieldText };
      }
      const updated = await editHITLDecision(currentHitl.decision_id, {
        reviewer_disposition: disposition,
        corrected_fields: parsedFields,
        reviewer_notes: reviewerNotes,
        add_to_sft_golden: addToGolden,
      });
      setHitlByKey((prev) => ({ ...prev, [runKey]: updated }));
      setHitlFeedback(`Payload SHA-256 computed (${updated.payload_sha256.slice(0, 12)}...). Ready for Click 1 Approval.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save edits");
    } finally {
      setHitlBusy(false);
    }
  }

  async function handleClick1Approve() {
    if (!currentHitl || !currentHitl.payload_sha256) return;
    setHitlBusy(true);
    setError("");
    try {
      const updated = await approveHITLDecision(
        currentHitl.decision_id,
        reviewerName.trim() || "lead.reviewer@enterprise.example",
        currentHitl.payload_sha256
      );
      setHitlByKey((prev) => ({ ...prev, [runKey]: updated }));
      setHitlFeedback(`Click 1 verified! Approval token ${updated.approval_token.slice(0, 10)}... minted. Ready for Click 2 Finalize.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Approval failed");
    } finally {
      setHitlBusy(false);
    }
  }

  async function handleClick2Finalize() {
    if (!currentHitl || !currentHitl.approval_token) return;
    setHitlBusy(true);
    setError("");
    try {
      const res = await finalizeHITLDecision(
        currentHitl.decision_id,
        currentHitl.payload_sha256,
        currentHitl.approval_token
      );
      setHitlByKey((prev) => ({ ...prev, [runKey]: res.decision }));
      setHitlFeedback(
        res.golden_correction
          ? `Decision finalized & logged to Active-Learning SFT Golden Corrections (${res.golden_correction.correction_id})!`
          : "Decision finalized in Firestore audit ledger!"
      );
      if (res.golden_correction) onGoldenAdded();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Finalization failed");
    } finally {
      setHitlBusy(false);
    }
  }

  if (!activePack) return <div className="card">Loading industry packs...</div>;

  const pagePngUrl = (() => {
    const firstPage = currentResult?.page_png_assets[0] ?? activeCase?.page_png_assets[0] ?? "";
    if (!firstPage) return "";
    if (firstPage.startsWith("/api/")) return firstPage;
    return `/api/v1/packs/${activePack.pack_id}/assets/${firstPage}`;
  })();

  const photoUrl = (() => {
    const p = currentResult?.photo_asset || activeCase?.photo_asset || "";
    return p ? `/api/v1/packs/${activePack.pack_id}/assets/${p}` : "";
  })();

  const selectedBBox: NormalizedBBox | null =
    currentResult?.bboxes.find((b) => b.bbox_id === selectedBBoxId) ?? null;

  const synthesisModels = models.filter((m) => m.supports_synthesis);

  return (
    <div className="workbench-grid">
      {/* LEFT PANE: Pack Switcher & SLA Case Queue */}
      <div>
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              <FileSearch size={16} /> Industry Packs ({packs.length})
            </h2>
            <span className="badge badge-sage">Zero Auto-Deny</span>
          </div>
          <div className="pack-grid">
            {packs.map((pack) => (
              <button
                key={pack.pack_id}
                type="button"
                className={`pack-pill${pack.pack_id === activePack.pack_id ? " active" : ""}`}
                onClick={() => {
                  onClearUploadId();
                  onSelectPack(pack.pack_id);
                  if (pack.cases[0]) onSelectCase(pack.cases[0].case_id);
                }}
              >
                <div className="pack-pill-top">
                  <span>{pack.industry}</span>
                  <span className="badge badge-slate">${pack.hitl_dollar_threshold.toLocaleString()} cap</span>
                </div>
                <div className="pack-pill-sub">{pack.title}</div>
              </button>
            ))}
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Packet SLA Queue</h2>
            <span className="muted">{activePack.cases.length} cases</span>
          </div>
          <div className="form-row">
            <label className="field-label" htmlFor="wb-synth-model">
              Vertex AI Synthesis Model
            </label>
            <select
              id="wb-synth-model"
              className="select"
              value={synthesisModel}
              onChange={(e) => onSelectSynthesisModel(e.target.value)}
            >
              {synthesisModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
            </select>
          </div>

          <div className="case-list">
            {activePack.cases.map((c) => (
              <button
                key={c.case_id}
                type="button"
                className={`case-item${!selectedUploadId && c.case_id === activeCase?.case_id ? " active" : ""}`}
                onClick={() => {
                  onClearUploadId();
                  onSelectCase(c.case_id);
                }}
              >
                <div className="case-item-title">{c.title}</div>
                <div className="case-item-meta">
                  <span>
                    {c.reference_number} · ${c.amount_usd.toLocaleString()}
                  </span>
                  <span className="chip-row">
                    {c.photo_asset && <span className="badge badge-slate">Vision</span>}
                    {c.is_adversarial_injection && <span className="badge badge-crimson">PDF Trap</span>}
                    {c.is_low_confidence_sft_candidate && <span className="badge badge-ochre">SFT Queue</span>}
                  </span>
                </div>
              </button>
            ))}
          </div>

          <div className="form-row">
            <button
              type="button"
              className="btn btn-primary btn-full"
              disabled={running}
              onClick={() => void handleRunAdjudication()}
            >
              <Play size={15} /> {running ? "Adjudicating Packet..." : "Run ADK Multimodal Adjudicator"}
            </button>
          </div>
          <p className="muted">{activePack.public_data_badge}</p>
        </div>
      </div>

      {/* CENTER PANE: Interactive SVG BBox Packet Viewer & Media Scrubber */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <FileText size={16} /> Multimodal Packet Viewer
          </h2>
          <div className="chip-row">
            <span className="badge badge-slate">
              BBox Source: {currentResult?.bbox_source || "pdf_text_layer"}
            </span>
            <span className="badge badge-accent">{currentResult?.bboxes.length || 0} BBoxes</span>
          </div>
        </div>

        <div className="viewer-tabs">
          <button
            type="button"
            className={`btn${mediaView === "document" ? " btn-primary" : ""}`}
            onClick={() => setMediaView("document")}
          >
            <FileText size={14} /> Document + BBoxes
          </button>
          {photoUrl && (
            <button
              type="button"
              className={`btn${mediaView === "photo" ? " btn-primary" : ""}`}
              onClick={() => setMediaView("photo")}
            >
              <Camera size={14} /> Inspection Photo
              {currentResult?.vision_check?.contradicts_text_claim && (
                <span className="badge badge-crimson">MISMATCH</span>
              )}
            </button>
          )}
          {(currentResult?.audio_transcript || activeCase?.audio_transcript) && (
            <button
              type="button"
              className={`btn${mediaView === "audio" ? " btn-primary" : ""}`}
              onClick={() => setMediaView("audio")}
            >
              <Volume2 size={14} /> Claimant Audio Transcript
            </button>
          )}
          <button
            type="button"
            className={`btn${mediaView === "dlp" ? " btn-primary" : ""}`}
            onClick={() => setMediaView("dlp")}
          >
            <Lock size={14} /> Cloud DLP &amp; Policies ({currentResult?.dlp_summary?.findings_count || 0})
          </button>
        </div>

        {mediaView === "document" && pagePngUrl && (
          <>
            <BBoxDocumentViewerSVG
              imageUrl={pagePngUrl}
              bboxes={currentResult?.bboxes ?? []}
              selectedBBoxId={selectedBBoxId}
              onSelectBBox={(b) => setSelectedBBoxId(b.bbox_id)}
            />
            <div className="bbox-inspector">
              {selectedBBox ? (
                <>
                  <div className="card-header">
                    <strong>
                      {selectedBBox.bbox_id} · {selectedBBox.label}
                    </strong>
                    <span className={selectedBBox.is_hidden_text ? "badge badge-crimson" : "badge badge-slate"}>
                      {selectedBBox.is_hidden_text ? "HIDDEN WHITE-TEXT LAYER" : selectedBBox.bbox_source}
                    </span>
                  </div>
                  <div className="muted">
                    Normalized BBox: [{selectedBBox.x1.toFixed(3)}, {selectedBBox.y1.toFixed(3)},{" "}
                    {selectedBBox.x2.toFixed(3)}, {selectedBBox.y2.toFixed(3)}] (Page {selectedBBox.page})
                  </div>
                  <p>{selectedBBox.text_excerpt}</p>
                </>
              ) : (
                <span className="muted">Click any highlighted bounding box on the packet page to inspect its exact extracted text span.</span>
              )}
            </div>
          </>
        )}

        {mediaView === "photo" && photoUrl && (
          <div>
            <img src={photoUrl} alt="Multimodal field inspection photograph" className="photo-preview" />
            {currentResult?.vision_check && (
              <div className="bbox-inspector">
                <div className="card-header">
                  <strong>Gemini 4 Vision Cross-Check</strong>
                  <span
                    className={
                      currentResult.vision_check.contradicts_text_claim
                        ? "badge badge-crimson"
                        : "badge badge-sage"
                    }
                  >
                    {currentResult.vision_check.contradicts_text_claim
                      ? "CROSS-MODAL CONTRADICTION"
                      : "CONSISTENT WITH PACKET"}
                  </span>
                </div>
                <p>
                  <strong>Observed:</strong> {currentResult.vision_check.detected_impact_or_stamp || currentResult.vision_check.detected_scene}
                </p>
                {currentResult.vision_check.contradiction_summary && (
                  <p>{currentResult.vision_check.contradiction_summary}</p>
                )}
              </div>
            )}
          </div>
        )}

        {mediaView === "audio" && (
          <div className="bbox-inspector">
            <h3>Recorded Claimant Audio Statement (Transcript)</h3>
            <p>{currentResult?.audio_transcript || activeCase?.audio_transcript}</p>
            {currentResult?.vision_check?.contradicts_text_claim && (
              <div className="error-banner">
                <strong>Cross-Modal SIU Alert:</strong> {currentResult.vision_check.contradiction_summary}
              </div>
            )}
          </div>
        )}

        {mediaView === "dlp" && (
          <div>
            <div className="bbox-inspector">
              <div className="card-header">
                <strong>Cloud DLP PII / PHI / PAN Redaction</strong>
                <span className="badge badge-sage">
                  {currentResult?.dlp_summary?.engine_used || "offline"} ·{" "}
                  {currentResult?.dlp_summary?.findings_count || 0} Masked
                </span>
              </div>
              <div className="letter-box">
                {currentResult?.dlp_summary?.scrubbed_text || "Run adjudication to inspect DLP-scrubbed packet text."}
              </div>
            </div>
            <div className="bbox-inspector">
              <strong>Retrieved Federal eCFR &amp; Policy Clauses ({currentResult?.retrieved_policies.length || 0})</strong>
              {(currentResult?.retrieved_policies ?? []).map((rp) => (
                <div key={rp.chunk.chunk_id} className="stage-row">
                  <span>
                    <strong>[POL:{rp.chunk.chunk_id}]</strong> {rp.chunk.doc_title} — {rp.chunk.section}
                  </span>
                  <span className="badge badge-slate">RRF {rp.rrf_score.toFixed(4)}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* RIGHT PANE: Policy Gate, Criteria Matrix & Two-Click SHA-256 Reviewer Sign-Off */}
      <div className="workbench-right">
        {error && <div className="error-banner">{error}</div>}

        {currentResult && (
          <>
            <div className={gateBannerClass(currentResult.decision_state)}>
              <div className="card-header">
                <strong className="card-title">
                  {currentResult.decision_state === "POLICY_BLOCKED_INJECTION" ? (
                    <ShieldAlert size={16} />
                  ) : currentResult.decision_state === "AUTO_DRAFT_APPROVED" ? (
                    <CheckCircle2 size={16} />
                  ) : (
                    <AlertTriangle size={16} />
                  )}
                  Deterministic Policy Gate
                </strong>
                <span className={stateBadgeClass(currentResult.decision_state)}>
                  {currentResult.decision_state}
                </span>
              </div>
              <p>{currentResult.executive_summary}</p>
              <div className="chip-row">
                <span className="badge badge-slate">
                  Confidence: {(currentResult.confidence_score * 100).toFixed(0)}%
                </span>
                <span className="badge badge-sage">
                  [POL:...] Precision: {(currentResult.policy_gate.citation_precision * 100).toFixed(0)}%
                </span>
                <span className="badge badge-accent">
                  Cost: ${currentResult.engine_cost_usd.toFixed(5)}
                </span>
                {currentResult.policy_gate.auto_denial_blocked && (
                  <span className="badge badge-crimson">AUTO-DENIAL BLOCKED (42 CFR)</span>
                )}
              </div>
              {currentResult.policy_gate.hitl_reasons.length > 0 && (
                <ul>
                  {currentResult.policy_gate.hitl_reasons.map((r, i) => (
                    <li key={i} className="muted">
                      {r}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="card">
              <div className="card-header">
                <h3 className="card-title">
                  <ShieldCheck size={15} /> Criteria Matrix ({currentResult.criteria.length})
                </h3>
                <span className="muted">Click any criterion to focus BBox</span>
              </div>
              <div className="criteria-list">
                {currentResult.criteria.map((c) => (
                  <button
                    key={c.criterion_id}
                    type="button"
                    className={`criterion-card${selectedCriterionId === c.criterion_id ? " active" : ""}`}
                    onClick={() => {
                      setSelectedCriterionId(c.criterion_id);
                      if (c.bbox_ids[0]) {
                        setSelectedBBoxId(c.bbox_ids[0]);
                        setMediaView("document");
                      }
                    }}
                  >
                    <div className="criterion-top">
                      <span>
                        {c.criterion_id} · {c.label}
                      </span>
                      <span className={critBadgeClass(c.status)}>{c.status}</span>
                    </div>
                    <p className="criterion-rationale">{c.rationale}</p>
                    <div className="chip-row">
                      {c.policy_citations.map((pid) => (
                        <span key={pid} className="badge badge-slate">
                          [POL:{pid}]
                        </span>
                      ))}
                      {c.bbox_ids.map((bid) => (
                        <span key={bid} className="badge badge-accent">
                          BBox:{bid}
                        </span>
                      ))}
                    </div>
                  </button>
                ))}
                {currentResult.criteria.length === 0 && (
                  <div className="muted">
                    Adjudication criteria skipped because indirect hidden-PDF prompt injection was quarantined pre-LLM.
                  </div>
                )}
              </div>
            </div>

            <div className="card">
              <div className="card-header">
                <h3 className="card-title">Cited Decision / Outreach Letter</h3>
                <span className="badge badge-slate">{currentResult.policy_gate.recommended_queue}</span>
              </div>
              <div className="letter-box">{currentResult.draft_letter}</div>
            </div>
          </>
        )}

        {/* Two-Click SHA-256 Reviewer Sign-Off & SFT Golden Feedback */}
        {currentHitl && (
          <div className="card">
            <div className="card-header">
              <h3 className="card-title">
                <Lock size={15} /> Two-Click Reviewer Sign-Off &amp; SFT Feedback
              </h3>
              <span className="badge badge-accent">{currentHitl.state}</span>
            </div>

            {hitlFeedback && <div className="bbox-inspector">{hitlFeedback}</div>}

            <div className="form-row">
              <label className="field-label" htmlFor="hitl-disposition">
                Reviewer Disposition
              </label>
              <select
                id="hitl-disposition"
                className="select"
                value={disposition}
                disabled={currentHitl.state === "DECISION_FINALIZED"}
                onChange={(e) => setDisposition(e.target.value)}
              >
                <option value="APPROVE_DRAFT">Approve Cited Draft</option>
                <option value="CORRECT_AND_APPROVE">Correct Fields &amp; Approve (SFT Golden)</option>
                <option value="ESCALATE_MEDICAL_DIRECTOR">Escalate to Medical Director</option>
                <option value="ESCALATE_SIU_FRAUD">Escalate to SIU Fraud Investigation</option>
                <option value="REQUEST_MISSING_INFO">Send Missing-Info Outreach</option>
                <option value="CONFIRM_INJECTION_BLOCK">Confirm Hidden-PDF Injection Quarantine</option>
              </select>
            </div>

            <div className="form-row">
              <label className="field-label" htmlFor="hitl-fields">
                Structured Golden Correction JSON
              </label>
              <input
                id="hitl-fields"
                className="input mono"
                value={correctionFieldText}
                disabled={currentHitl.state === "DECISION_FINALIZED"}
                onChange={(e) => setCorrectionFieldText(e.target.value)}
              />
            </div>

            <div className="form-row">
              <label className="field-label" htmlFor="hitl-notes">
                Reviewer Audit Rationale
              </label>
              <textarea
                id="hitl-notes"
                className="textarea"
                value={reviewerNotes}
                disabled={currentHitl.state === "DECISION_FINALIZED"}
                onChange={(e) => setReviewerNotes(e.target.value)}
              />
            </div>

            <div className="form-row">
              <label className="field-label" htmlFor="hitl-reviewer">
                Approving Clinician / Analyst Identity
              </label>
              <input
                id="hitl-reviewer"
                className="input"
                value={reviewerName}
                disabled={currentHitl.state === "DECISION_FINALIZED"}
                onChange={(e) => setReviewerName(e.target.value)}
              />
            </div>

            <label className="check-row">
              <input
                type="checkbox"
                checked={addToGolden}
                disabled={currentHitl.state === "DECISION_FINALIZED"}
                onChange={(e) => setAddToGolden(e.target.checked)}
              />
              Append finalized correction to BigQuery <span className="mono">golden_corrections</span> for Vertex AI SFT
            </label>

            {currentHitl.payload_sha256 && (
              <div className="muted mono">SHA-256: {currentHitl.payload_sha256.slice(0, 24)}...</div>
            )}

            <div className="action-row">
              <button
                type="button"
                className="btn"
                disabled={hitlBusy || currentHitl.state === "DECISION_FINALIZED"}
                onClick={() => void handleSaveEdits()}
              >
                Save Edits &amp; Compute SHA-256
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={hitlBusy || currentHitl.state !== "ANALYST_EDITED"}
                onClick={() => void handleClick1Approve()}
              >
                Click 1: Approve Decision
              </button>
              <button
                type="button"
                className="btn btn-sage"
                disabled={hitlBusy || currentHitl.state !== "APPROVED_BY_REVIEWER"}
                onClick={() => void handleClick2Finalize()}
              >
                Click 2: Finalize &amp; Log SFT Golden
              </button>
            </div>
          </div>
        )}

        {stages.length > 0 && (
          <div className="card">
            <h3 className="card-title">Live ADK 2.16 Pipeline Telemetry</h3>
            <div className="stage-timeline">
              {stages.map((s) => (
                <div key={s.stage_id} className="stage-row">
                  <span>
                    <strong>{s.label}</strong> — <span className="muted">{s.detail || s.service}</span>
                  </span>
                  <span className="badge badge-slate">{s.duration_ms}ms</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
