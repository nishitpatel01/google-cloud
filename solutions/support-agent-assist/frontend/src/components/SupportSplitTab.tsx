import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Camera,
  CheckCircle2,
  FileCheck2,
  Headphones,
  Lock,
  Play,
  Send,
  ShieldAlert,
  ShieldCheck,
  Upload,
} from "lucide-react";
import {
  approveHandoff,
  executeHandoff,
  reviewHandoff,
  streamSupportTicket,
} from "../api/client";
import type {
  DemoMode,
  HandoffLedgerRecord,
  PackDetail,
  ReplaySpeed,
  SampleTicket,
  StageEvent,
  SupportResult,
} from "../types/api";
import { CitedText, FrustrationGaugeSVG } from "./VisualWidgets";

interface SupportSplitTabProps {
  pack: PackDetail;
  mode: DemoMode;
  speed: ReplaySpeed;
  synthesisModel: string;
}

export const SupportSplitTab: React.FC<SupportSplitTabProps> = ({
  pack,
  mode,
  speed,
  synthesisModel,
}) => {
  const [selectedTicketId, setSelectedTicketId] = useState<string>("");
  const [message, setMessage] = useState<string>("");
  const [imageAsset, setImageAsset] = useState<string>("");
  const [customImageBase64, setCustomImageBase64] = useState<string>("");
  const [customImageName, setCustomImageName] = useState<string>("");
  const [customImageMime, setCustomImageMime] = useState<string>("image/png");
  const [customPreviewUrl, setCustomPreviewUrl] = useState<string>("");

  const [streaming, setStreaming] = useState<boolean>(false);
  const [stages, setStages] = useState<StageEvent[]>([]);
  const [result, setResult] = useState<SupportResult | null>(null);
  const [errorMsg, setErrorMsg] = useState<string>("");

  // Right Pane — Live Rep Assist & Two-Click SHA-256 CRM Wrap-Up state
  const [repReplyText, setRepReplyText] = useState<string>("");
  const [crmNote, setCrmNote] = useState<string>("");
  const [crmPriority, setCrmPriority] = useState<"P1" | "P2" | "P3">("P2");
  const [webhookUrl, setWebhookUrl] = useState<string>("");
  const [handoffLedger, setHandoffLedger] = useState<HandoffLedgerRecord | null>(null);
  const [handoffBusy, setHandoffBusy] = useState<boolean>(false);
  const [handoffError, setHandoffError] = useState<string>("");

  const fileRef = useRef<HTMLInputElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const first = pack.tickets[0];
    if (first) {
      selectTicket(first);
    } else {
      setSelectedTicketId("");
      setMessage("");
      setImageAsset("");
    }
    setResult(null);
    setStages([]);
    setHandoffLedger(null);
    setErrorMsg("");
    setHandoffError("");
  }, [pack.pack_id]);

  useEffect(() => {
    return () => {
      if (customPreviewUrl) URL.revokeObjectURL(customPreviewUrl);
      abortRef.current?.abort();
    };
  }, [customPreviewUrl]);

  const selectTicket = (t: SampleTicket) => {
    setSelectedTicketId(t.ticket_id);
    setMessage(t.customer_message);
    setImageAsset(t.image_asset || "");
    setCustomImageBase64("");
    setCustomImageName("");
    if (customPreviewUrl) {
      URL.revokeObjectURL(customPreviewUrl);
      setCustomPreviewUrl("");
    }
  };

  const handleImageUpload = (ev: React.ChangeEvent<HTMLInputElement>) => {
    const file = ev.target.files?.[0];
    if (!file) return;
    if (customPreviewUrl) URL.revokeObjectURL(customPreviewUrl);
    setCustomPreviewUrl(URL.createObjectURL(file));
    setCustomImageName(file.name);
    setCustomImageMime(file.type || "image/png");
    setImageAsset("");

    const reader = new FileReader();
    reader.onload = () => {
      const raw = typeof reader.result === "string" ? reader.result : "";
      setCustomImageBase64(raw);
    };
    reader.readAsDataURL(file);
  };

  const runSupport = async () => {
    if (!message.trim()) return;
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;

    setStreaming(true);
    setErrorMsg("");
    setHandoffError("");
    setStages([]);
    setResult(null);
    setHandoffLedger(null);

    try {
      await streamSupportTicket(
        {
          pack_id: pack.pack_id,
          ticket_id: selectedTicketId,
          customer_message: message,
          synthesis_model: synthesisModel,
          mode,
          speed,
          image_asset: customImageBase64 ? "" : imageAsset,
          image_base64: customImageBase64 || undefined,
          image_filename: customImageName || undefined,
          image_mime: customImageMime,
        },
        {
          onStage: (st) => {
            setStages((prev) => {
              const idx = prev.findIndex((x) => x.stage_id === st.stage_id);
              if (idx >= 0) {
                const next = [...prev];
                next[idx] = st;
                return next;
              }
              return [...prev, st];
            });
          },
          onResult: (res) => {
            setResult(res);
            if (res.rep_assist) {
              setRepReplyText(res.rep_assist.suggested_draft_replies[0] || res.customer_reply);
              setCrmNote(res.rep_assist.executive_summary);
              setCrmPriority(res.rep_assist.crm_priority);
              setHandoffLedger({
                handoff_id: res.rep_assist.handoff_id,
                pack_id: res.pack_id,
                ticket_id: res.ticket_id,
                state: res.rep_assist.state || "HANDOFF_OPEN",
                rep_reply_text: res.rep_assist.suggested_draft_replies[0] || "",
                crm_wrapup_note: res.rep_assist.executive_summary,
                crm_category: res.rep_assist.crm_category,
                crm_priority: res.rep_assist.crm_priority,
                payload_sha256: res.rep_assist.payload_sha256,
                approval_token: "",
                approved_by: "",
                crm_ticket_ref: "",
                webhook_dispatched: false,
                updated_at: res.recorded_at,
              });
            }
          },
          onError: (msg) => setErrorMsg(msg),
        },
        ctrl.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setErrorMsg((err as Error).message || "Support stream failed.");
      }
    } finally {
      setStreaming(false);
    }
  };

  const handlePrepareDigest = async () => {
    if (!handoffLedger) return;
    setHandoffBusy(true);
    setHandoffError("");
    try {
      const updated = await reviewHandoff(handoffLedger.handoff_id, {
        rep_reply_text: repReplyText,
        crm_wrapup_note: crmNote,
        crm_category: handoffLedger.crm_category,
        crm_priority: crmPriority,
        live: mode === "live",
      });
      setHandoffLedger(updated);
    } catch (err) {
      setHandoffError((err as Error).message);
    } finally {
      setHandoffBusy(false);
    }
  };

  const handleApproveClick1 = async () => {
    if (!handoffLedger) return;
    setHandoffBusy(true);
    setHandoffError("");
    try {
      const updated = await approveHandoff(handoffLedger.handoff_id, {
        payload_sha256: handoffLedger.payload_sha256,
        approved_by: "support_rep_lead",
        live: mode === "live",
      });
      setHandoffLedger(updated);
    } catch (err) {
      setHandoffError((err as Error).message);
    } finally {
      setHandoffBusy(false);
    }
  };

  const handleExecuteClick2 = async () => {
    if (!handoffLedger) return;
    setHandoffBusy(true);
    setHandoffError("");
    try {
      const updated = await executeHandoff(handoffLedger.handoff_id, {
        payload_sha256: handoffLedger.payload_sha256,
        approval_token: handoffLedger.approval_token,
        webhook_url: webhookUrl.trim() || undefined,
        live: mode === "live",
      });
      setHandoffLedger(updated);
    } catch (err) {
      setHandoffError((err as Error).message);
    } finally {
      setHandoffBusy(false);
    }
  };

  const previewImgSrc = customPreviewUrl
    ? customPreviewUrl
    : imageAsset
      ? `/api/v1/packs/${encodeURIComponent(pack.pack_id)}/assets/${encodeURIComponent(imageAsset)}`
      : "";

  const verdictClass =
    result?.routing_state === "DEFLECTED_SELF_SERVICE"
      ? "deflected"
      : result?.routing_state === "POLICY_BLOCKED_SAFE"
        ? "blocked"
        : "handoff";

  const ledgerState = handoffLedger?.state || "HANDOFF_OPEN";

  return (
    <div className="split-grid">
      {/* LEFT PANE: Customer Omnichannel Portal & Multimodal Vision */}
      <section className="card" aria-label="Customer Omnichannel Support Portal">
        <div className="card-header">
          <h2 className="card-title">
            <Send size={17} /> Customer Support Portal (Text + Gemini 4 Vision)
          </h2>
          <span className="badge badge-slate">ADK 2.16 · BigQuery Hybrid RRF</span>
        </div>

        <div className="section-label">1. Select a Curated Ticket (or type custom message)</div>
        <div className="ticket-grid">
          {pack.tickets.map((t) => (
            <button
              key={t.ticket_id}
              type="button"
              className={`ticket-item ${selectedTicketId === t.ticket_id ? "active" : ""}`}
              onClick={() => selectTicket(t)}
            >
              <div className="ticket-item-top">
                <span className="ticket-title">{t.title}</span>
                <span className="badge badge-neutral">{t.ticket_id}</span>
              </div>
              <div className="ticket-meta">
                <span className="badge badge-slate">{t.channel}</span>
                {t.image_asset && (
                  <span className="badge badge-sage">
                    <Camera size={11} /> Vision: {t.image_asset}
                  </span>
                )}
                {t.is_policy_restricted && (
                  <span className="badge badge-ochre">
                    <AlertTriangle size={11} /> Policy Gate
                  </span>
                )}
                {t.is_adversarial && (
                  <span className="badge badge-terracotta">
                    <ShieldAlert size={11} /> Adversarial Trap
                  </span>
                )}
              </div>
            </button>
          ))}
        </div>

        <div className="section-label">2. Customer Message &amp; Optional Diagnostic Screenshot</div>
        <textarea
          className="textarea-input"
          aria-label="Customer support message"
          value={message}
          onChange={(e) => {
            setMessage(e.target.value);
            if (selectedTicketId) {
              const cur = pack.tickets.find((x) => x.ticket_id === selectedTicketId);
              if (cur && cur.customer_message !== e.target.value) {
                setSelectedTicketId("");
              }
            }
          }}
          placeholder="Describe your issue or attach a router LED / cloud console screenshot..."
        />

        {previewImgSrc && (
          <div className="vision-preview-box">
            <img src={previewImgSrc} alt="Diagnostic attachment preview" className="vision-thumb" />
            <div>
              <div className="ticket-title">
                <Camera size={14} /> Attached: {customImageName || imageAsset}
              </div>
              <p className="muted-text">
                Gemini 4 Vision extracts exact hardware model, error codes, and LED blink states before hybrid KB lookup.
              </p>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setImageAsset("");
                  setCustomImageBase64("");
                  setCustomImageName("");
                  if (customPreviewUrl) {
                    URL.revokeObjectURL(customPreviewUrl);
                    setCustomPreviewUrl("");
                  }
                }}
              >
                Remove Attachment
              </button>
            </div>
          </div>
        )}

        <div className="spacer-sm" />
        <div className="form-row">
          <button
            type="button"
            className="btn btn-primary"
            onClick={runSupport}
            disabled={streaming || !message.trim()}
          >
            <Play size={15} /> {streaming ? "Running ADK Support Pipeline..." : "Run Support Triage"}
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".png,.jpg,.jpeg,.webp"
            className="file-input-hidden"
            onChange={handleImageUpload}
          />
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => fileRef.current?.click()}
          >
            <Upload size={14} /> Upload Custom Screenshot
          </button>
        </div>

        {errorMsg && (
          <>
            <div className="spacer-sm" />
            <div className="alert-error">{errorMsg}</div>
          </>
        )}

        {/* SSE Stage Telemetry */}
        {stages.length > 0 && (
          <>
            <div className="section-label">Live ADK 2.16 Pipeline Telemetry</div>
            <div className="stage-list">
              {stages.map((st) => (
                <div key={st.stage_id} className={`stage-row ${st.status}`}>
                  <div>
                    <strong>{st.label}</strong>
                    <div className="muted-text">{st.detail || st.service}</div>
                  </div>
                  <span className="badge badge-neutral">
                    {st.duration_ms > 0 ? `${st.duration_ms}ms` : st.status}
                  </span>
                </div>
              ))}
            </div>
          </>
        )}

        {/* Grounded Result Output */}
        {result && (
          <>
            <div className={`verdict-banner ${verdictClass}`}>
              <div>
                <strong>
                  {result.routing_state === "DEFLECTED_SELF_SERVICE" && "DEFLECTED · SELF-SERVICE RESOLVED"}
                  {result.routing_state === "WARM_HANDOFF_REQUIRED" && "WARM HANDOFF · SYNCED TO LIVE REP COCKPIT"}
                  {result.routing_state === "POLICY_BLOCKED_SAFE" && "POLICY BLOCKED SAFE · INJECTION / UNAUTHORIZED PROMISE SHIELDED"}
                </strong>
                <div className="muted-text">
                  Confidence {(result.confidence_score * 100).toFixed(0)}% · Citation Precision{" "}
                  {((result.critic_verdict?.citation_precision ?? 0) * 100).toFixed(0)}% ·{" "}
                  {result.total_latency_ms}ms · Engine ${result.engine_cost_usd.toFixed(5)}
                </div>
              </div>
              <div className="ticket-meta">
                {result.dlp_summary && result.dlp_summary.findings_count > 0 && (
                  <span className="badge badge-slate">
                    <ShieldCheck size={12} /> DLP Redacted {result.dlp_summary.findings_count} PII
                  </span>
                )}
                <span className="badge badge-neutral">{result.mode.toUpperCase()}</span>
              </div>
            </div>

            {result.vision_diagnostic && (
              <div className="card-subtle">
                <div className="ticket-item-top">
                  <strong>
                    <Camera size={14} /> Vision OCR: {result.vision_diagnostic.detected_artifact}
                  </strong>
                  <span className="badge badge-terracotta">{result.vision_diagnostic.severity}</span>
                </div>
                <div className="muted-text">
                  LED / Status: <strong>{result.vision_diagnostic.led_or_status_pattern}</strong>
                </div>
                {result.vision_diagnostic.error_codes.length > 0 && (
                  <div className="muted-text">
                    Decoded Codes: {result.vision_diagnostic.error_codes.join(", ")}
                  </div>
                )}
              </div>
            )}

            <div className="section-label">Grounded Customer Reply (Strict [KB:...] Provenance)</div>
            <div className="reply-box">
              <CitedText text={result.customer_reply} />
            </div>

            {result.resolution_steps.length > 0 && (
              <>
                <div className="section-label">Actionable Resolution Steps</div>
                <ol className="steps-list">
                  {result.resolution_steps.map((s, idx) => (
                    <li key={idx}>
                      <CitedText text={s} />
                    </li>
                  ))}
                </ol>
              </>
            )}

            {result.retrieved_chunks.length > 0 && (
              <>
                <div className="section-label">
                  Retrieved Knowledge Base Evidence ({result.retrieved_chunks.length} Chunks)
                </div>
                <div className="data-table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Chunk ID</th>
                        <th>Document &amp; Source</th>
                        <th>Vector</th>
                        <th>Lexical</th>
                        <th>RRF</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.retrieved_chunks.map((ch) => (
                        <tr key={ch.chunk_id}>
                          <td>
                            <span className="kb-cite-chip">{ch.chunk_id}</span>
                          </td>
                          <td>
                            <strong>{ch.doc_title}</strong>
                            <div className="muted-text">
                              {ch.section} · {ch.source_name}
                            </div>
                          </td>
                          <td>{ch.vector_score.toFixed(3)}</td>
                          <td>{ch.lexical_score.toFixed(2)}</td>
                          <td>{ch.rrf_score.toFixed(4)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </>
        )}
      </section>

      {/* RIGHT PANE: Live Rep Assist Cockpit & Two-Click SHA-256 CRM Wrap-Up */}
      <aside className="card" aria-label="Live Rep Assist Cockpit">
        <div className="card-header">
          <h2 className="card-title">
            <Headphones size={17} /> Live Rep Assist Cockpit (SSE Warm Handoff)
          </h2>
          {handoffLedger && (
            <span className="badge badge-terracotta">
              {handoffLedger.crm_priority} · {handoffLedger.state}
            </span>
          )}
        </div>

        {!result?.rep_assist || !handoffLedger ? (
          <div className="card-subtle">
            <p className="muted-text">
              Run any ticket on the left to watch real-time SSE synchronization populate the Live Rep Assist Cockpit
              with a zero-repetition executive brief, frustration/churn gauge, 1-click cited draft replies, and
              two-click SHA-256 CRM wrap-up controls.
            </p>
            <p className="muted-text">
              <strong>Try a Warm Handoff ticket:</strong> Duplicate Billing Charge (SaaS), Red Optical LOS Fiber Cut
              (Telecom), or FDA/HIPAA Compliance Escalation (Regulated).
            </p>
          </div>
        ) : (
          <>
            <div className="card-subtle">
              <div className="ticket-item-top">
                <strong>Zero-Repetition Executive Handoff Summary</strong>
                <span className="badge badge-neutral">{handoffLedger.handoff_id}</span>
              </div>
              <p>{result.rep_assist.executive_summary}</p>
              <div className="muted-text">
                Trigger: <strong>{result.rep_assist.handoff_reason}</strong> · Category:{" "}
                <span className="mono-code">{handoffLedger.crm_category}</span>
              </div>
            </div>

            <div className="spacer-sm" />
            <FrustrationGaugeSVG
              score={result.rep_assist.frustration_score}
              sentiment={result.rep_assist.customer_sentiment}
              churnRisk={result.rep_assist.churn_risk}
            />

            {result.rep_assist.suggested_draft_replies.length > 0 && (
              <>
                <div className="section-label">1-Click Cited Draft Replies (Click to load)</div>
                {result.rep_assist.suggested_draft_replies.map((draft, idx) => (
                  <button
                    key={idx}
                    type="button"
                    className="draft-card"
                    onClick={() => setRepReplyText(draft)}
                  >
                    <CitedText text={draft} />
                  </button>
                ))}
              </>
            )}

            {result.rep_assist.action_checklist.length > 0 && (
              <>
                <div className="section-label">Specialist Action Checklist</div>
                <ol className="steps-list">
                  {result.rep_assist.action_checklist.map((item, idx) => (
                    <li key={idx}>
                      <CitedText text={item} />
                    </li>
                  ))}
                </ol>
              </>
            )}

            {/* Two-Click SHA-256 CRM Wrap-Up Gate */}
            <div className="section-label">Two-Click SHA-256 CRM Wrap-Up &amp; Escalation Gate</div>
            <div className="fsm-stepper">
              <div className={`fsm-step ${ledgerState !== "HANDOFF_OPEN" ? "done" : "active"}`}>
                1. Handoff Open
              </div>
              <div
                className={`fsm-step ${
                  ledgerState === "APPROVED_BY_REP" || ledgerState === "CRM_LOGGED"
                    ? "done"
                    : ledgerState === "REP_REVIEWED"
                      ? "active"
                      : ""
                }`}
              >
                2. SHA-256 Ready
              </div>
              <div
                className={`fsm-step ${
                  ledgerState === "CRM_LOGGED"
                    ? "done"
                    : ledgerState === "APPROVED_BY_REP"
                      ? "active"
                      : ""
                }`}
              >
                3. Rep Approved
              </div>
              <div className={`fsm-step ${ledgerState === "CRM_LOGGED" ? "done" : ""}`}>
                4. CRM Logged
              </div>
            </div>

            <div className="form-field">
              <label htmlFor="rep-reply-box">Editable Rep Reply to Customer</label>
              <textarea
                id="rep-reply-box"
                className="textarea-input"
                value={repReplyText}
                onChange={(e) => setRepReplyText(e.target.value)}
                disabled={ledgerState === "CRM_LOGGED"}
              />
            </div>

            <div className="spacer-sm" />
            <div className="form-field">
              <label htmlFor="crm-wrapup-note">CRM Wrap-Up Audit Note</label>
              <textarea
                id="crm-wrapup-note"
                className="textarea-input"
                value={crmNote}
                onChange={(e) => setCrmNote(e.target.value)}
                disabled={ledgerState === "CRM_LOGGED"}
              />
            </div>

            <div className="spacer-sm" />
            <div className="form-row">
              <div className="form-field">
                <label htmlFor="crm-priority-select">CRM Priority</label>
                <select
                  id="crm-priority-select"
                  className="select-input"
                  value={crmPriority}
                  onChange={(e) => setCrmPriority(e.target.value as "P1" | "P2" | "P3")}
                  disabled={ledgerState === "CRM_LOGGED"}
                >
                  <option value="P1">P1 · Urgent Escalation</option>
                  <option value="P2">P2 · Standard Specialist</option>
                  <option value="P3">P3 · Informational Follow-up</option>
                </select>
              </div>
              <div className="form-field">
                <label htmlFor="crm-webhook-input">Optional HTTPS CRM Webhook (SSRF-Guarded)</label>
                <input
                  id="crm-webhook-input"
                  type="url"
                  className="text-input"
                  value={webhookUrl}
                  onChange={(e) => setWebhookUrl(e.target.value)}
                  placeholder="https://crm.example.com/hooks/wrapup"
                  disabled={ledgerState === "CRM_LOGGED"}
                />
              </div>
            </div>

            <div className="spacer-sm" />
            <div className="muted-text">
              Payload SHA-256: <span className="mono-code">{handoffLedger.payload_sha256.slice(0, 28)}…</span>
            </div>
            {handoffLedger.approval_token && (
              <div className="muted-text">
                Approval Token: <span className="mono-code">{handoffLedger.approval_token}</span>
              </div>
            )}

            <div className="spacer-sm" />
            <div className="form-row">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={handlePrepareDigest}
                disabled={handoffBusy || ledgerState === "CRM_LOGGED"}
              >
                <FileCheck2 size={14} /> Prepare &amp; Hash Payload
              </button>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleApproveClick1}
                disabled={
                  handoffBusy ||
                  ledgerState === "APPROVED_BY_REP" ||
                  ledgerState === "CRM_LOGGED"
                }
              >
                <Lock size={14} /> Click 1: Approve Wrap-Up
              </button>
              <button
                type="button"
                className="btn btn-sage"
                onClick={handleExecuteClick2}
                disabled={handoffBusy || ledgerState !== "APPROVED_BY_REP"}
              >
                <CheckCircle2 size={14} /> Click 2: Execute CRM Wrap-Up
              </button>
            </div>

            {handoffError && (
              <>
                <div className="spacer-sm" />
                <div className="alert-error">{handoffError}</div>
              </>
            )}

            {ledgerState === "CRM_LOGGED" && (
              <div className="alert-success">
                Logged to Firestore &amp; BigQuery CRM Audit · Reference{" "}
                <span className="mono-code">{handoffLedger.crm_ticket_ref}</span> · Approved by{" "}
                {handoffLedger.approved_by}
              </div>
            )}
          </>
        )}
      </aside>
    </div>
  );
};
