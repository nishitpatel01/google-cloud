import { AlertTriangle, CheckCircle2, Lock, Play, RotateCcw, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { approveRemediation, executeRemediation, previewRemediation } from "../api/client";
import type {
  ApprovalRecordResponse,
  DryRunPreviewResponse,
  IncidentVerdict,
  RemediationOptionPayload,
  SagaExecutionResponse,
} from "../types/warroom";
import { formatUsd } from "../utils/format";

interface RemediationPanelProps {
  packId: string;
  incidentId: string;
  verdict: IncidentVerdict;
  options: RemediationOptionPayload[];
  recommendedOptionId: string;
  mode: "replay" | "live";
}

export function RemediationPanel({
  packId,
  incidentId,
  verdict,
  options,
  recommendedOptionId,
  mode,
}: RemediationPanelProps) {
  const [selectedOptId, setSelectedOptId] = useState<string>(
    recommendedOptionId || options[0]?.option_id || ""
  );
  const [preview, setPreview] = useState<DryRunPreviewResponse | null>(null);
  const [approval, setApproval] = useState<ApprovalRecordResponse | null>(null);
  const [execution, setExecution] = useState<SagaExecutionResponse | null>(null);
  const [dryRun, setDryRun] = useState<boolean>(true);
  const [simulateFailure, setSimulateFailure] = useState<boolean>(false);
  const [busy, setBusy] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const activeOpt =
    options.find((o) => o.option_id === selectedOptId) ??
    options.find((o) => o.option_id === recommendedOptionId) ??
    options[0] ??
    null;

  const isBenign = verdict === "BENIGN_FALSE_POSITIVE";

  const handleSelectOption = (optId: string) => {
    setSelectedOptId(optId);
    setPreview(null);
    setApproval(null);
    setExecution(null);
    setError(null);
  };

  const handlePreview = async () => {
    if (!activeOpt) return;
    setBusy(true);
    setError(null);
    try {
      const res = await previewRemediation({
        pack_id: packId,
        incident_id: incidentId,
        option_id: activeOpt.option_id,
        verdict,
      });
      setPreview(res);
      setApproval(null);
      setExecution(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleApproveAndExecute = async () => {
    if (!activeOpt || !preview) return;
    setBusy(true);
    setError(null);
    try {
      const idemKey = `ui-${incidentId}-${activeOpt.option_id}-${Date.now().toString(36)}`;
      const appr = await approveRemediation({
        pack_id: packId,
        incident_id: incidentId,
        option_id: activeOpt.option_id,
        verdict,
        idempotency_key: idemKey,
        approver_identity: "war-room-lead",
        mode,
      });
      setApproval(appr);
      const saga = await executeRemediation({
        pack_id: packId,
        incident_id: incidentId,
        option_id: activeOpt.option_id,
        approval_token: appr.approval_token,
        idempotency_key: idemKey,
        dry_run: dryRun,
        simulate_step2_failure: simulateFailure,
        mode,
      });
      setExecution(saga);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  if (!activeOpt) return null;

  return (
    <div className="card">
      <div className="card-header">
        <h3 className="card-title">
          <Lock size={15} aria-hidden="true" />
          Mandatory Two-Click Lead Approval &amp; Atomic Cloud Workflows Saga
        </h3>
        <span className="badge badge-info">Zero Autonomous Mutations</span>
      </div>

      {isBenign && (
        <div className="banner banner-verified">
          <span>
            <ShieldCheck size={15} aria-hidden="true" />{" "}
            <strong>Verified Benign False Positive:</strong> Containment and production mutations are
            deterministically blocked by policy.
          </span>
          <span className="badge badge-verified">DISMISSED_BENIGN</span>
        </div>
      )}

      <div className="stack-sm">
        {options.map((opt) => {
          const selected = opt.option_id === activeOpt.option_id;
          return (
            <div
              key={opt.option_id}
              className={`option-card${selected ? " option-card-selected" : ""}`}
            >
              <div className="row-wrap">
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => handleSelectOption(opt.option_id)}
                >
                  {selected ? "Selected" : "Select Option"}
                </button>
                <strong>{opt.title}</strong>
                {opt.option_id === recommendedOptionId && (
                  <span className="badge badge-verified">Recommended</span>
                )}
                {opt.requires_vp_escalation && (
                  <span className="badge badge-modeled">
                    <AlertTriangle size={12} aria-hidden="true" />
                    VP Escalation Required (Margin Floor)
                  </span>
                )}
              </div>
              <div className="row-wrap">
                <span className="badge">Workflow: {opt.workflow_name}</span>
                <span className="badge">Action Cost: {formatUsd(opt.estimated_action_cost_usd)}</span>
                <span className="badge badge-verified">
                  Avoided Loss: {formatUsd(opt.avoided_loss_usd)}
                </span>
                <span className="badge">Net Value: {formatUsd(opt.net_value_usd)}</span>
              </div>
              <pre className="code-block">{opt.command_or_diff}</pre>
            </div>
          );
        })}
      </div>

      {!isBenign && (
        <div className="stack-md">
          <div className="row-wrap">
            <button type="button" className="btn" disabled={busy} onClick={handlePreview}>
              Step 1 · Preview Dry-Run Diff &amp; SHA-256 Digest
            </button>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={dryRun}
                onChange={(e) => setDryRun(e.target.checked)}
              />
              Safe Dry-Run Mode
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={simulateFailure}
                onChange={(e) => setSimulateFailure(e.target.checked)}
              />
              <RotateCcw size={13} aria-hidden="true" />
              Simulate Step-2 Failure → Auto-Rollback Compensation
            </label>
          </div>

          {preview && (
            <div className="dag-detail-box stack-sm">
              <div className="row-wrap">
                <span className="badge badge-info">State: {preview.state}</span>
                <span className="mono">SHA-256: {preview.plan_sha256.slice(0, 24)}…</span>
              </div>
              <div className="stage-sub">{preview.policy_reason}</div>
              {preview.compensation_steps.length > 0 && (
                <div className="stage-sub">
                  Compensation Plan: {preview.compensation_steps.join(" · ")}
                </div>
              )}
              <div>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy || !preview.policy_allowed}
                  onClick={handleApproveAndExecute}
                >
                  <Play size={14} aria-hidden="true" />
                  Step 2 · Approve Digest &amp; Execute Cloud Workflows Saga
                </button>
              </div>
            </div>
          )}

          {error && <div className="banner banner-danger">{error}</div>}

          {execution && (
            <div
              className={`banner ${
                execution.compensation_triggered ? "banner-modeled" : "banner-verified"
              }`}
            >
              <div>
                <strong>
                  {execution.compensation_triggered
                    ? "Automatic Compensation Rollback Succeeded (Zero Orphaned State)"
                    : "Atomic Cloud Workflows Saga Completed"}
                </strong>
                <div className="stage-sub">
                  Execution: <span className="mono">{execution.execution_id}</span> · Mode:{" "}
                  {execution.mode} · Workflow: {execution.workflow_name}
                  {approval ? ` · Approved by ${approval.approver_identity}` : ""}
                </div>
              </div>
              <span
                className={`badge ${
                  execution.compensation_triggered ? "badge-modeled" : "badge-verified"
                }`}
              >
                <CheckCircle2 size={12} aria-hidden="true" />
                {execution.final_state}
              </span>
            </div>
          )}

          {execution && (
            <div className="saga-step-list">
              {execution.steps.map((s) => (
                <div key={s.step_id} className="saga-step-row">
                  <div>
                    <strong>{s.title}</strong> <span className="badge">{s.system}</span>
                    <div className="stage-sub">{s.detail}</div>
                  </div>
                  <span
                    className={`badge ${
                      s.status === "SUCCEEDED"
                        ? "badge-verified"
                        : s.status === "FAILED"
                          ? "badge-danger"
                          : "badge-modeled"
                    }`}
                  >
                    {s.status}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
