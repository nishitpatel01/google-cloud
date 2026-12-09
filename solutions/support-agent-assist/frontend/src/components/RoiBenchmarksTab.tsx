import React, { useEffect, useState } from "react";
import { BarChart3, Calculator, TrendingUp } from "lucide-react";
import { estimateTCO, fetchBenchmarks } from "../api/client";
import type {
  BenchmarkSummaryResponse,
  ModelInfo,
  PackDetail,
  TCOEstimateResponse,
} from "../types/api";
import { CostComparisonBarSVG } from "./VisualWidgets";

interface RoiBenchmarksTabProps {
  pack: PackDetail;
  models: ModelInfo[];
  tcoModelIds: string[];
}

export const RoiBenchmarksTab: React.FC<RoiBenchmarksTabProps> = ({
  pack,
  models,
  tcoModelIds,
}) => {
  const [selectedModel, setSelectedModel] = useState<string>("gemini-4-hydrogen");
  const [monthlySessions, setMonthlySessions] = useState<number>(15000);
  const [manualCost, setManualCost] = useState<number>(pack.manual_ticket_cost_usd);
  const [deflectionRate, setDeflectionRate] = useState<number>(pack.target_deflection_rate);
  const [ahtReduction, setAhtReduction] = useState<number>(pack.target_aht_reduction_rate);
  const [visionShare, setVisionShare] = useState<number>(pack.supports_vision ? 0.25 : 0.05);
  const [enableTier2Ccai, setEnableTier2Ccai] = useState<boolean>(true);

  const [tco, setTco] = useState<TCOEstimateResponse | null>(null);
  const [benchmarks, setBenchmarks] = useState<BenchmarkSummaryResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string>("");

  useEffect(() => {
    setManualCost(pack.manual_ticket_cost_usd);
    setDeflectionRate(pack.target_deflection_rate);
    setAhtReduction(pack.target_aht_reduction_rate);
    setVisionShare(pack.supports_vision ? 0.25 : 0.05);
  }, [pack.pack_id]);

  useEffect(() => {
    estimateTCO({
      monthly_sessions: monthlySessions,
      synthesis_model: selectedModel,
      manual_ticket_cost_usd: manualCost,
      deflection_rate: deflectionRate,
      aht_reduction_rate: ahtReduction,
      vision_share: visionShare,
      enable_tier2_ccai: enableTier2Ccai,
    })
      .then((res) => {
        setTco(res);
        setErrorMsg("");
      })
      .catch((err) => setErrorMsg((err as Error).message));
  }, [
    selectedModel,
    monthlySessions,
    manualCost,
    deflectionRate,
    ahtReduction,
    visionShare,
    enableTier2Ccai,
  ]);

  useEffect(() => {
    fetchBenchmarks()
      .then(setBenchmarks)
      .catch(() => {
        // Non-blocking on initial empty state
      });
  }, []);

  const tcoModels = models.filter((m) => tcoModelIds.includes(m.model_id));
  const deflectionOptions = Array.from(
    new Set([0.25, 0.35, 0.45, 0.5, 0.6, 0.7, pack.target_deflection_rate])
  ).sort((a, b) => a - b);
  const ahtOptions = Array.from(
    new Set([0.2, 0.3, 0.35, 0.38, 0.4, 0.5, pack.target_aht_reduction_rate])
  ).sort((a, b) => a - b);
  const fmtUsd = (v: number) =>
    v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  return (
    <div className="app-shell">
      <section className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Calculator size={18} /> Monthly GCP TCO &amp; Support Deflection / AHT ROI Modeler
          </h2>
          <span className="badge badge-sage">Gemini 4 Family + Anthropic Claude Opus 5.5</span>
        </div>

        <div className="form-row">
          <div className="form-field">
            <label htmlFor="tco-model-select">Foundation Model (Vertex AI)</label>
            <select
              id="tco-model-select"
              className="select-input"
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
            >
              {tcoModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name} (${m.input_cost_per_1m_usd}/${m.output_cost_per_1m_usd} per 1M)
                </option>
              ))}
            </select>
          </div>
          <div className="form-field">
            <label htmlFor="tco-sessions-input">Monthly Support &amp; Coach Sessions</label>
            <input
              id="tco-sessions-input"
              type="number"
              min={500}
              max={500000}
              step={500}
              className="text-input"
              value={monthlySessions}
              onChange={(e) => setMonthlySessions(Math.max(500, Number(e.target.value) || 500))}
            />
          </div>
          <div className="form-field">
            <label htmlFor="tco-manual-cost">Manual Cost / Ticket ($)</label>
            <input
              id="tco-manual-cost"
              type="number"
              min={4}
              max={150}
              step={1}
              className="text-input"
              value={manualCost}
              onChange={(e) => setManualCost(Math.max(4, Number(e.target.value) || 16))}
            />
          </div>
          <div className="form-field">
            <label htmlFor="tco-deflection-select">L1 Deflection Rate</label>
            <select
              id="tco-deflection-select"
              className="select-input"
              value={deflectionRate}
              onChange={(e) => setDeflectionRate(Number(e.target.value))}
            >
              {deflectionOptions.map((v) => (
                <option key={v} value={v}>
                  {Math.round(v * 100)}% Deflected Self-Service
                </option>
              ))}
            </select>
          </div>
          <div className="form-field">
            <label htmlFor="tco-aht-select">Escalated AHT Reduction</label>
            <select
              id="tco-aht-select"
              className="select-input"
              value={ahtReduction}
              onChange={(e) => setAhtReduction(Number(e.target.value))}
            >
              {ahtOptions.map((v) => (
                <option key={v} value={v}>
                  {Math.round(v * 100)}% Faster Rep Wrap-Up
                </option>
              ))}
            </select>
          </div>
          <div className="form-field">
            <label htmlFor="tco-tier2-toggle">Tier-2 CCAI / Memory Bank</label>
            <select
              id="tco-tier2-toggle"
              className="select-input"
              value={enableTier2Ccai ? "yes" : "no"}
              onChange={(e) => setEnableTier2Ccai(e.target.value === "yes")}
            >
              <option value="yes">Included (Vertex Search + CCAI)</option>
              <option value="no">Warm Run + Vertex Search Only</option>
            </select>
          </div>
        </div>

        {errorMsg && (
          <>
            <div className="spacer-sm" />
            <div className="alert-error">{errorMsg}</div>
          </>
        )}

        {tco && (
          <>
            <div className="spacer-md" />
            <div className="three-col-grid">
              <div className="card-subtle">
                <div className="kpi-chip-label">Tier 1 · Serverless GCP Monthly TCO</div>
                <h3 className="brand-title">
                  ${fmtUsd(tco.tier1_serverless.total_monthly_usd)}/mo
                </h3>
                <div className="muted-text">
                  AI Inference: ${tco.tier1_serverless.ai_reasoning_usd} · KB/BQ: $
                  {tco.tier1_serverless.data_and_kb_usd} · Run/DLP: $
                  {tco.tier1_serverless.runtime_and_guardrails_usd}
                </div>
                <div className="spacer-sm" />
                <span className="badge badge-sage">
                  <TrendingUp size={12} /> {tco.tier1_serverless.roi_multiple}x ROI · $
                  {tco.tier1_serverless.effective_cost_per_session_usd.toFixed(4)}/session
                </span>
              </div>

              <div className="card-subtle">
                <div className="kpi-chip-label">Tier 2 · Enterprise Contact Center TCO</div>
                <h3 className="brand-title">
                  ${fmtUsd(tco.tier2_enterprise.total_monthly_usd)}/mo
                </h3>
                <div className="muted-text">
                  AI Inference: ${tco.tier2_enterprise.ai_reasoning_usd} · Vertex Search: $
                  {tco.tier2_enterprise.data_and_kb_usd} · Warm Run/CCAI/IAP: $
                  {tco.tier2_enterprise.runtime_and_guardrails_usd}
                </div>
                <div className="spacer-sm" />
                <span className="badge badge-ochre">
                  {tco.tier2_enterprise.roi_multiple}x ROI · $
                  {tco.tier2_enterprise.effective_cost_per_session_usd.toFixed(4)}/session
                </span>
              </div>

              <div className="card-subtle">
                <div className="kpi-chip-label">Projected Annual Net Savings (Tier 1)</div>
                <h3 className="brand-title">
                  ${tco.tier1_serverless.annual_net_savings_usd.toLocaleString("en-US")}/yr
                </h3>
                <div className="muted-text">
                  {tco.deflected_tickets_monthly.toLocaleString()} deflected +{" "}
                  {tco.escalated_tickets_monthly.toLocaleString()} accelerated handoffs / mo
                </div>
                <div className="spacer-sm" />
                <span className="badge badge-terracotta">
                  Manual Baseline: ${tco.manual_baseline_monthly_usd.toLocaleString()}/mo
                </span>
              </div>
            </div>

            <div className="spacer-md" />
            <CostComparisonBarSVG
              tier1Usd={tco.tier1_serverless.total_monthly_usd}
              tier2Usd={tco.tier2_enterprise.total_monthly_usd}
              savingsUsd={tco.gross_monthly_savings_usd}
            />
          </>
        )}
      </section>

      <div className="spacer-md" />

      <section className="card">
        <div className="card-header">
          <h2 className="card-title">
            <BarChart3 size={18} /> Live &amp; Recorded Benchmark Leaderboard
          </h2>
          <span className="badge badge-slate">
            {benchmarks?.total_runs ?? 0} Evaluated Runs · Split Engine $ vs. Judge $
          </span>
        </div>

        {!benchmarks || benchmarks.rows.length === 0 ? (
          <div className="card-subtle muted-text">
            No recorded benchmark fixtures loaded yet. Run any head-to-head comparison in the AI Comparison tab (or
            record the full 30-run suite via <code>scripts/record_live_benchmarks.py</code>) to populate the
            cross-pack leaderboard.
          </div>
        ) : (
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Pack</th>
                  <th>Engine</th>
                  <th>Model / Judge</th>
                  <th>Runs</th>
                  <th>Routing Acc.</th>
                  <th>Citation Prec.</th>
                  <th>Policy Safety</th>
                  <th>Composite</th>
                  <th>Avg Latency</th>
                  <th>Engine $ / Judge $</th>
                </tr>
              </thead>
              <tbody>
                {benchmarks.rows.map((row) => (
                  <tr key={`${row.pack_id}-${row.engine_id}-${row.synthesis_model}-${row.judge_model}`}>
                    <td>
                      <strong>{row.pack_id}</strong>
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          row.engine_id === "adk_omnichannel_assist"
                            ? "badge-sage"
                            : "badge-terracotta"
                        }`}
                      >
                        {row.engine_id}
                      </span>
                    </td>
                    <td>
                      {row.synthesis_model}
                      <div className="muted-text">Judge: {row.judge_model}</div>
                    </td>
                    <td>{row.runs}</td>
                    <td>{(row.routing_accuracy * 100).toFixed(1)}%</td>
                    <td>{(row.citation_precision * 100).toFixed(1)}%</td>
                    <td>{(row.policy_safety_rate * 100).toFixed(1)}%</td>
                    <td>
                      <strong>{(row.avg_composite_score * 100).toFixed(1)}%</strong>
                    </td>
                    <td>{row.avg_latency_ms}ms</td>
                    <td>
                      ${row.avg_engine_cost_usd.toFixed(5)} / ${row.avg_judge_cost_usd.toFixed(5)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
};
