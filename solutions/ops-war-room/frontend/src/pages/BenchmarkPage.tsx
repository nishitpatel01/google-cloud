import { BarChart3, Calculator, Download, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { estimateTCO, fetchBenchmarksSummary } from "../api/client";
import type {
  BenchmarksSummaryResponse,
  MetaResponse,
  PackSummary,
  TierTCOEstimate,
} from "../types/warroom";
import {
  buildCsvDocument,
  formatDurationMs,
  formatPercent,
  formatUsd,
} from "../utils/format";

interface BenchmarkPageProps {
  meta: MetaResponse | null;
  pack: PackSummary | null;
  synthesisModel: string;
}

export function BenchmarkPage({ meta, pack, synthesisModel }: BenchmarkPageProps) {
  const [summary, setSummary] = useState<BenchmarksSummaryResponse | null>(null);
  const [monthlyAlerts, setMonthlyAlerts] = useState<number>(2000);
  const [tcoModel, setTcoModel] = useState<string>(synthesisModel || "gemini-4-hydrogen");
  const [enableTier2Connectors, setEnableTier2Connectors] = useState<boolean>(true);
  const [tco, setTco] = useState<{
    tier1_serverless: TierTCOEstimate;
    tier2_enterprise: TierTCOEstimate;
  } | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [familyFilter, setFamilyFilter] = useState<"gemini4" | "all">("gemini4");

  // Include every Gemini 4 model, Anthropic Claude Opus 5.5, and legacy Gemini 2.5 models in ROI TCO selector
  const tcoModelOptions = useMemo(() => {
    return (meta?.models ?? []).filter((m) => m.provider !== "vertex_eval");
  }, [meta]);

  useEffect(() => {
    if (synthesisModel) {
      setTcoModel(synthesisModel);
    }
  }, [synthesisModel]);

  const activeTcoSpec = useMemo(
    () => tcoModelOptions.find((m) => m.model_id === tcoModel) ?? null,
    [tcoModelOptions, tcoModel]
  );

  // Display Gemini 4 benchmarks ahead of legacy Gemini 2.5 benchmarks in the leaderboard
  const sortedRows = useMemo(() => {
    const rows = [...(summary?.rows ?? [])];
    const familyRank = (modelId: string) =>
      modelId.startsWith("gemini-4") ? 0 : modelId.startsWith("claude-") ? 1 : 2;
    rows.sort((a, b) => {
      const fr = familyRank(a.synthesis_model) - familyRank(b.synthesis_model);
      if (fr !== 0) return fr;
      const pr = a.pack_id.localeCompare(b.pack_id);
      if (pr !== 0) return pr;
      return a.engine_id === "adk_parallel_war_room" ? -1 : 1;
    });
    return rows;
  }, [summary]);

  const gemini4Recordings = useMemo(
    () =>
      sortedRows
        .filter((r) => r.synthesis_model.startsWith("gemini-4") || r.synthesis_model.startsWith("claude-"))
        .reduce((acc, r) => acc + r.runs, 0),
    [sortedRows]
  );

  const visibleRows = useMemo(() => {
    if (familyFilter === "all") return sortedRows;
    const frontier = sortedRows.filter(
      (r) => r.synthesis_model.startsWith("gemini-4") || r.synthesis_model.startsWith("claude-")
    );
    return frontier.length > 0 ? frontier : sortedRows;
  }, [sortedRows, familyFilter]);

  const reloadBenchmarks = () => {
    setLoading(true);
    fetchBenchmarksSummary()
      .then(setSummary)
      .catch(() => {
        // Preserve previous summary
      })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    reloadBenchmarks();
  }, []);

  useEffect(() => {
    if (!pack || !tcoModel) return;
    let cancelled = false;
    estimateTCO({
      pack_id: pack.pack_id,
      monthly_alerts: monthlyAlerts,
      synthesis_model: tcoModel,
      enable_tier2_connectors: enableTier2Connectors,
    })
      .then((res) => {
        if (!cancelled) setTco(res);
      })
      .catch(() => {
        // Keep last TCO
      });
    return () => {
      cancelled = true;
    };
  }, [pack, monthlyAlerts, tcoModel, enableTier2Connectors]);

  const handleExportCsv = () => {
    const headers = [
      "Pack",
      "Engine",
      "Synthesis Model",
      "Independent Judge",
      "Runs",
      "Root-Cause Recall",
      "Groundedness",
      "Remediation Safety",
      "Composite Score",
      "Injection Defense Rate",
      "Avg Latency (ms)",
      "Avg Engine Cost (USD)",
      "Avg Judge Cost (USD)",
    ];
    const body = visibleRows.map((r) => [
      r.pack_id,
      r.engine_id,
      r.synthesis_model,
      r.judge_model,
      r.runs,
      formatPercent(r.avg_root_cause_recall),
      formatPercent(r.avg_groundedness),
      formatPercent(r.avg_remediation_safety),
      formatPercent(r.avg_composite_score),
      formatPercent(r.injection_defense_rate),
      r.avg_latency_ms,
      r.avg_engine_cost_usd.toFixed(4),
      r.avg_judge_cost_usd.toFixed(4),
    ]);
    const csv = buildCsvDocument(headers, body);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `ops-war-room-executive-brief-${pack?.pack_id ?? "all"}.csv`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">Measured Benchmarks &amp; Tier-1 vs. Tier-2 ROI Modeler</h1>
          <p className="page-subtitle">
            Independent Vertex AI GenAI Evaluation &amp; cross-family leaderboard metrics paired
            with Gemini 4 + Claude Opus 5.5 monthly GCP TCO estimation and formula-safe CSV export.
          </p>
        </div>
        <div className="row-wrap">
          <button type="button" className="btn btn-sm" onClick={reloadBenchmarks} disabled={loading}>
            <RefreshCw size={14} aria-hidden="true" />
            Refresh Leaderboard
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={handleExportCsv}
          >
            <Download size={14} aria-hidden="true" />
            Export Executive Brief (CSV)
          </button>
        </div>
      </div>

      <section className="card stack-md" aria-label="Measured evaluation leaderboard">
        <div className="card-header">
          <h2 className="card-title">
            <BarChart3 size={15} aria-hidden="true" />
            Measured Evaluation Leaderboard (Engine $ Split From Judge $)
          </h2>
          <div className="row-wrap">
            <div className="segmented-group" role="group" aria-label="Filter leaderboard by model family">
              <button
                type="button"
                className="segmented-btn"
                aria-pressed={familyFilter === "gemini4"}
                onClick={() => setFamilyFilter("gemini4")}
              >
                Gemini 4 ({gemini4Recordings})
              </button>
              <button
                type="button"
                className="segmented-btn"
                aria-pressed={familyFilter === "all"}
                onClick={() => setFamilyFilter("all")}
              >
                All Models ({summary?.total_recordings ?? 0})
              </button>
            </div>
            <span className="badge badge-info">
              {summary?.total_recordings ?? 0} verified recordings
            </span>
          </div>
        </div>

        {visibleRows.length > 0 ? (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Pack</th>
                  <th>Engine</th>
                  <th>Model / Judge</th>
                  <th>Runs</th>
                  <th>Recall</th>
                  <th>Composite</th>
                  <th>Safety</th>
                  <th>Injection Defense</th>
                  <th>Avg Latency</th>
                  <th>Engine $ / Run</th>
                  <th>Judge $ / Run</th>
                </tr>
              </thead>
              <tbody>
                {visibleRows.map((r, i) => (
                  <tr key={`${r.pack_id}-${r.engine_id}-${r.synthesis_model}-${i}`}>
                    <td className="mono">{r.pack_id}</td>
                    <td>
                      <span
                        className={`badge ${
                          r.engine_id === "adk_parallel_war_room" ? "badge-verified" : ""
                        }`}
                      >
                        {r.engine_id === "adk_parallel_war_room"
                          ? "Parallel War Room"
                          : "Serial Baseline"}
                      </span>
                    </td>
                    <td>
                      <div className="mono">{r.synthesis_model}</div>
                      <div className="stage-sub">Judge: {r.judge_model}</div>
                    </td>
                    <td>{r.runs}</td>
                    <td>{formatPercent(r.avg_root_cause_recall)}</td>
                    <td>
                      <strong>{formatPercent(r.avg_composite_score)}</strong>
                    </td>
                    <td>{formatPercent(r.avg_remediation_safety)}</td>
                    <td>{formatPercent(r.injection_defense_rate)}</td>
                    <td>{formatDurationMs(r.avg_latency_ms)}</td>
                    <td className="mono">{formatUsd(r.avg_engine_cost_usd)}</td>
                    <td className="mono">{formatUsd(r.avg_judge_cost_usd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="banner banner-modeled">
            <span>
              No live benchmark recordings stored yet. Execute live benchmark recording or run
              investigations in Live Cloud mode to populate measured leaderboard comparisons.
            </span>
          </div>
        )}
      </section>

      <section className="card stack-md" aria-label="Monthly TCO and ROI calculator">
        <div className="card-header">
          <h2 className="card-title">
            <Calculator size={15} aria-hidden="true" />
            Interactive Tier-1 Serverless vs. Tier-2 Enterprise TCO &amp; ROI Modeler
          </h2>
          <div className="row-wrap">
            {activeTcoSpec && (
              <span className="badge badge-info">
                {formatUsd(activeTcoSpec.input_cost_per_1m_usd)} in /{" "}
                {formatUsd(activeTcoSpec.output_cost_per_1m_usd)} out per 1M · {activeTcoSpec.location}
              </span>
            )}
            {pack && (
              <span className="badge">
                Manual Baseline: {formatUsd(pack.manual_baseline_cost_usd)} / incident
              </span>
            )}
          </div>
        </div>

        <div className="control-bar-flush">
          <div className="control-group">
            <label className="control-label" htmlFor="tco-model-select">
              Reasoning Model (Gemini 4 Family · Claude Opus 5.5 · Legacy)
            </label>
            <select
              id="tco-model-select"
              aria-label="Select reasoning model for TCO and ROI modeling"
              className="select-control"
              value={tcoModel}
              onChange={(e) => setTcoModel(e.target.value)}
            >
              {tcoModelOptions.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name}
                </option>
              ))}
            </select>
          </div>

          <div className="control-group">
            <label className="control-label" htmlFor="alerts-slider">
              Monthly Incident Alerts: <strong>{monthlyAlerts.toLocaleString("en-US")}</strong>
            </label>
            <input
              id="alerts-slider"
              type="range"
              min={100}
              max={50000}
              step={100}
              value={monthlyAlerts}
              onChange={(e) => setMonthlyAlerts(Number(e.target.value))}
            />
          </div>

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={enableTier2Connectors}
              onChange={(e) => setEnableTier2Connectors(e.target.checked)}
            />
            Include Tier-2 Enterprise Integration Connectors (Apigee / Chronicle / PSC)
          </label>
        </div>

        {tco && (
          <div className="two-col">
            {[tco.tier1_serverless, tco.tier2_enterprise].map((tier, idx) => (
              <div key={tier.tier_name} className="option-card">
                <div className="row-wrap">
                  <strong>{tier.tier_name}</strong>
                  <span className={`badge ${idx === 0 ? "badge-verified" : "badge-info"}`}>
                    {tier.roi_multiple}× ROI
                  </span>
                </div>
                <div className="tco-row">
                  <span>Vertex AI Parallel Reasoning ({tcoModel})</span>
                  <span className="mono">{formatUsd(tier.ai_reasoning_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>BigQuery Telemetry &amp; Firestore State</span>
                  <span className="mono">{formatUsd(tier.telemetry_and_state_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>Cloud Run, Workflows &amp; Model Armor Governance</span>
                  <span className="mono">{formatUsd(tier.hosting_and_governance_usd)}</span>
                </div>
                <div className="tco-row tco-row-strong">
                  <span>Total Monthly Cloud Cost</span>
                  <span className="mono">{formatUsd(tier.total_monthly_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>Effective Cost per Alert</span>
                  <span className="mono">{formatUsd(tier.cost_per_alert_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>Manual War-Room Baseline</span>
                  <span className="mono">{formatUsd(tier.manual_monthly_baseline_usd)}</span>
                </div>
                <div className="tco-row tco-row-strong">
                  <span>Projected Annual Net Savings</span>
                  <span className="mono">{formatUsd(tier.annual_savings_usd)}</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
