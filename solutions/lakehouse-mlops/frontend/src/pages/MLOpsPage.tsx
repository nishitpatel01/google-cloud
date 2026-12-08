import {
  Activity,
  CheckCircle2,
  Mail,
  Play,
  RefreshCw,
  ShieldCheck,
  ShieldAlert,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  approveCTPromotion,
  draftCSMSave,
  fetchDriftReport,
  fetchMLOpsAccounts,
  promoteCTChallenger,
  triggerCTRetrain,
} from "../api/client";
import { DriftComparisonBars, ShapleyWaterfall } from "../components/DataChart";
import type {
  AccountRiskPrediction,
  CSMDraftResponse,
  CTRunRecord,
  DriftReport,
  ExecutionMode,
} from "../types/lakehouse";
import { formatPercent, formatUsd } from "../utils/format";

interface MLOpsPageProps {
  mode: ExecutionMode;
  synthesisModel: string;
  onRunningChange: (running: boolean) => void;
}

export function MLOpsPage({ mode, synthesisModel, onRunningChange }: MLOpsPageProps) {
  const [accounts, setAccounts] = useState<AccountRiskPrediction[]>([]);
  const [sourceTag, setSourceTag] = useState<string>("");
  const [totalArrRisk, setTotalArrRisk] = useState<number>(0);
  const [selectedId, setSelectedId] = useState<string>("");
  const [csmDraft, setCsmDraft] = useState<CSMDraftResponse | null>(null);
  const [drafting, setDrafting] = useState<boolean>(false);

  const [severity, setSeverity] = useState<number>(0.0);
  const [drift, setDrift] = useState<DriftReport | null>(null);
  const [simulateFailure, setSimulateFailure] = useState<boolean>(false);
  const [ctRun, setCtRun] = useState<CTRunRecord | null>(null);
  const [ctBusy, setCtBusy] = useState<boolean>(false);
  const [error, setError] = useState<string>("");

  const loadAccounts = async () => {
    try {
      const res = await fetchMLOpsAccounts(15, mode);
      setAccounts(res.accounts);
      setSourceTag(res.source);
      setTotalArrRisk(res.total_arr_at_risk_usd);
      if (res.accounts.length > 0 && !selectedId) {
        setSelectedId(res.accounts[0].customer_id);
      }
    } catch (err) {
      setError((err as Error).message);
    }
  };

  useEffect(() => {
    loadAccounts();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  useEffect(() => {
    let cancelled = false;
    fetchDriftReport(severity)
      .then((d) => {
        if (!cancelled) setDrift(d);
      })
      .catch(() => {
        // Keep previous drift snapshot
      });
    return () => {
      cancelled = true;
    };
  }, [severity]);

  const selectedAccount =
    accounts.find((a) => a.customer_id === selectedId) ?? accounts[0] ?? null;

  const handleDraftCSM = async () => {
    if (!selectedAccount) return;
    setDrafting(true);
    setError("");
    try {
      const draft = await draftCSMSave({
        account: selectedAccount,
        synthesis_model: synthesisModel,
        mode,
      });
      setCsmDraft(draft);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setDrafting(false);
    }
  };

  const handleRetrain = async () => {
    setCtBusy(true);
    onRunningChange(true);
    setError("");
    try {
      const rec = await triggerCTRetrain({
        drift_psi: drift?.max_psi ?? 0.25,
        simulate_gate_failure: simulateFailure,
        mode,
      });
      setCtRun(rec);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setCtBusy(false);
      onRunningChange(false);
    }
  };

  const handleApprove = async () => {
    if (!ctRun) return;
    setCtBusy(true);
    setError("");
    try {
      const updated = await approveCTPromotion({
        ct_run_id: ctRun.ct_run_id,
        challenger_sha256: ctRun.challenger_sha256,
        approved_by: "mlops_lead",
        mode,
      });
      setCtRun(updated);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setCtBusy(false);
    }
  };

  const handlePromote = async () => {
    if (!ctRun) return;
    setCtBusy(true);
    setError("");
    try {
      const updated = await promoteCTChallenger({
        ct_run_id: ctRun.ct_run_id,
        challenger_sha256: ctRun.challenger_sha256,
        approval_token: ctRun.approval_token,
        mode,
      });
      setCtRun(updated);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setCtBusy(false);
    }
  };

  const driftBadgeClass =
    drift?.overall_status === "DRIFT_BREACHED"
      ? "badge-danger"
      : drift?.overall_status === "DRIFT_WARNING"
      ? "badge-modeled"
      : "badge-verified";

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Churn Risk, Shapley Explainability &amp; Live Drift CT Cockpit</h1>
          <p className="page-subtitle">
            Real IBM Telco Customer Churn trained in BigQuery ML (
            <code className="mono">ML.EXPLAIN_PREDICT</code> Shapley
            attributions, protected attributes excluded from training) with live PSI drift &amp;
            two-click Vertex AI Model Registry promotion.
          </p>
        </div>
        <div className="row-wrap">
          <span className="badge badge-verified">
            <ShieldCheck size={12} aria-hidden="true" />
            Fairness-by-Design (gender &amp; senior_citizen excluded)
          </span>
          {sourceTag && <span className="badge badge-info">{sourceTag}</span>}
        </div>
      </div>

      {error && (
        <div className="banner banner-danger" role="alert">
          <span>{error}</span>
        </div>
      )}

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">Flagged High-Risk Cohort</div>
          <div className="kpi-value">{accounts.length} Accounts</div>
          <div className="kpi-sub">
            BQML eval holdout (<code className="mono">churn_champion_xgb</code>)
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Annual ARR at Risk (Top {accounts.length})</div>
          <div className="kpi-value">{formatUsd(totalArrRisk)}</div>
          <div className="kpi-sub">Probability-weighted annual recurring revenue</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Live Max Feature PSI</div>
          <div className="kpi-value">{drift ? drift.max_psi.toFixed(4) : "0.0000"}</div>
          <div className="kpi-sub">Threshold: 0.10 Warning · 0.20 CT Breach</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">CT Promotion State</div>
          <div className="kpi-value">{ctRun ? ctRun.state : "CHAMPION ACTIVE"}</div>
          <div className="kpi-sub">Two-click SHA-256 lead approval required</div>
        </div>
      </div>

      <div className="two-col">
        <section className="card stack-sm" aria-label="At-risk customer accounts">
          <div className="card-header">
            <h2 className="card-title">At-Risk Accounts (Click to Inspect Shapley Drivers)</h2>
            <button type="button" className="btn btn-sm" onClick={loadAccounts}>
              <RefreshCw size={12} aria-hidden="true" />
              Refresh
            </button>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Account</th>
                  <th>Contract</th>
                  <th>Tenure</th>
                  <th>Monthly</th>
                  <th>Churn Prob</th>
                  <th>ARR @ Risk</th>
                </tr>
              </thead>
              <tbody>
                {accounts.map((a) => (
                  <tr
                    key={a.customer_id}
                    className={`row-clickable ${selectedAccount?.customer_id === a.customer_id ? "row-selected" : ""}`}
                    onClick={() => {
                      setSelectedId(a.customer_id);
                      setCsmDraft(null);
                    }}
                  >
                    <td className="mono">{a.customer_id}</td>
                    <td>{a.contract_type}</td>
                    <td>{a.tenure_months}m</td>
                    <td className="mono">{formatUsd(a.monthly_charges_usd)}</td>
                    <td>
                      <span className={`badge ${a.risk_tier === "HIGH" ? "badge-danger" : "badge-modeled"}`}>
                        {formatPercent(a.churn_probability)}
                      </span>
                    </td>
                    <td className="mono">{formatUsd(a.annual_arr_at_risk_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section className="card stack-sm" aria-label="Shapley waterfall and CSM save playbook">
          {selectedAccount ? (
            <>
              <div className="card-header">
                <h2 className="card-title">Account {selectedAccount.customer_id} · Shapley Explainability</h2>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={handleDraftCSM}
                  disabled={drafting}
                >
                  <Mail size={13} aria-hidden="true" />
                  {drafting ? "Drafting..." : "Draft Gemini 4 CSM Save Playbook"}
                </button>
              </div>
              <ShapleyWaterfall
                attributions={selectedAccount.top_attributions}
                customerId={selectedAccount.customer_id}
              />
              <div className="banner banner-info">
                <span>
                  <strong>Recommended Offer:</strong> {selectedAccount.recommended_action}
                </span>
              </div>
              {csmDraft && (
                <div className="option-card">
                  <div className="row-between">
                    <strong>{csmDraft.subject}</strong>
                    <span className="badge">
                      {csmDraft.synthesis_model} · {formatUsd(csmDraft.cost_usd)}
                    </span>
                  </div>
                  <pre className="code-block">{csmDraft.email_body}</pre>
                </div>
              )}
            </>
          ) : (
            <div className="banner banner-info">
              <span>Loading at-risk accounts...</span>
            </div>
          )}
        </section>
      </div>

      <section className="card stack-md" aria-label="Live drift simulator and automated CT pipeline">
        <div className="card-header">
          <h2 className="card-title">
            <Activity size={14} aria-hidden="true" />
            Live Covariate Drift Simulator (PSI / JS) &amp; Automated Continuous Training (CT) Gate
          </h2>
          {drift && (
            <span className={`badge ${driftBadgeClass}`}>
              {drift.overall_status} · Max PSI {drift.max_psi.toFixed(4)}
            </span>
          )}
        </div>

        <div className="control-bar-flush">
          <div className="control-group control-group-grow">
            <label className="control-label" htmlFor="drift-severity-slider">
              Inject Pricing &amp; Usage Covariate Drift Severity:{" "}
              <strong>{Math.round(severity * 100)}%</strong>
            </label>
            <input
              id="drift-severity-slider"
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={severity}
              onChange={(e) => setSeverity(Number(e.target.value))}
            />
          </div>

          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setSeverity(0.85)}
          >
            Inject Pricing Shock (85%)
          </button>

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={simulateFailure}
              onChange={(e) => setSimulateFailure(e.target.checked)}
            />
            Simulate Fairness / AUC Gate Failure (Retain Champion)
          </label>

          <button
            type="button"
            data-testid="trigger-ct-btn"
            className="btn btn-primary"
            onClick={handleRetrain}
            disabled={ctBusy}
          >
            <Play size={14} aria-hidden="true" />
            {ctBusy ? "Running CT Pipeline..." : "Trigger Automated CT Retrain"}
          </button>
        </div>

        {drift && (
          <div className="three-col">
            {drift.features.slice(0, 3).map((feat) => (
              <div key={feat.feature} className="option-card">
                <div className="row-between">
                  <strong className="mono">{feat.feature}</strong>
                  <span
                    className={`badge ${
                      feat.status === "DRIFT_BREACHED"
                        ? "badge-danger"
                        : feat.status === "DRIFT_WARNING"
                        ? "badge-modeled"
                        : "badge-verified"
                    }`}
                  >
                    PSI {feat.psi.toFixed(3)} · JSD {feat.js_divergence.toFixed(3)}
                  </span>
                </div>
                <DriftComparisonBars feature={feat} />
              </div>
            ))}
          </div>
        )}

        {ctRun && ctRun.gate_evaluation && (
          <div className="option-card stack-sm">
            <div className="row-between">
              <div className="row-wrap">
                <strong>CT Run {ctRun.ct_run_id}</strong>
                <span
                  className={`badge ${
                    ctRun.state === "PROMOTED_TO_VERTEX" || ctRun.state === "GATE_PASSED" || ctRun.state === "APPROVED_BY_LEAD"
                      ? "badge-verified"
                      : "badge-danger"
                  }`}
                >
                  {ctRun.state}
                </span>
                <span className="badge mono">SHA-256: {ctRun.challenger_sha256.slice(0, 14)}…</span>
              </div>

              <div className="row-wrap">
                {ctRun.state === "GATE_PASSED" && (
                  <button
                    type="button"
                    data-testid="approve-ct-btn"
                    className="btn btn-primary btn-sm"
                    onClick={handleApprove}
                    disabled={ctBusy}
                  >
                    <CheckCircle2 size={13} aria-hidden="true" />
                    Step 1: Lead Approve Challenger
                  </button>
                )}
                {ctRun.state === "APPROVED_BY_LEAD" && (
                  <button
                    type="button"
                    data-testid="promote-ct-btn"
                    className="btn btn-sage btn-sm"
                    onClick={handlePromote}
                    disabled={ctBusy}
                  >
                    <ShieldCheck size={13} aria-hidden="true" />
                    Step 2: Promote to Vertex AI Model Registry
                  </button>
                )}
              </div>
            </div>

            <div className="three-col">
              <div className="kpi-card">
                <div className="kpi-label">Champion vs. Challenger ROC-AUC</div>
                <div className="kpi-value">
                  {ctRun.gate_evaluation.champion_roc_auc.toFixed(4)} →{" "}
                  {ctRun.gate_evaluation.challenger_roc_auc.toFixed(4)}
                </div>
                <div className="kpi-sub">
                  Delta: {ctRun.gate_evaluation.auc_delta >= 0 ? "+" : ""}
                  {ctRun.gate_evaluation.auc_delta.toFixed(4)}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Post-Hoc Demographic Parity</div>
                <div className="kpi-value">
                  FPR Gap {ctRun.gate_evaluation.fairness_audit.max_fpr_gap.toFixed(3)} · TPR Gap{" "}
                  {ctRun.gate_evaluation.fairness_audit.max_tpr_gap.toFixed(3)}
                </div>
                <div className="kpi-sub">Ceilings: FPR ≤ 0.10 · TPR ≤ 0.12</div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Vertex AI Model Registry</div>
                <div className="kpi-value">
                  {ctRun.vertex_model_resource ? "Promoted" : ctRun.gate_evaluation.gate_passed ? "Awaiting Lead" : "Champion Retained"}
                </div>
                <div className="kpi-sub mono">
                  {ctRun.vertex_model_resource || "Zero unapproved promotions"}
                </div>
              </div>
            </div>

            <div className={`banner ${ctRun.gate_evaluation.gate_passed ? "banner-verified" : "banner-danger"}`}>
              <span>
                {ctRun.gate_evaluation.gate_passed ? (
                  <CheckCircle2 size={14} aria-hidden="true" />
                ) : (
                  <ShieldAlert size={14} aria-hidden="true" />
                )}{" "}
                {ctRun.gate_evaluation.reasons.join(" · ")}
              </span>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
