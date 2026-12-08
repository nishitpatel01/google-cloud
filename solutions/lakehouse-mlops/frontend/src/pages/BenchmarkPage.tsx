import { BarChart3, Calculator, Download, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { estimateTCO, fetchBenchmarksSummary } from "../api/client";
import type {
  BenchmarksSummaryResponse,
  MetaResponse,
  PackSummary,
  TierTCOEstimate,
} from "../types/lakehouse";
import {
  buildCsvDocument,
  formatBytes,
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
  const [monthlyQueries, setMonthlyQueries] = useState<number>(1000);
  const [tcoModel, setTcoModel] = useState<string>(synthesisModel || "gemini-4-hydrogen");
  const [enableTier2Gov, setEnableTier2Gov] = useState<boolean>(true);
  const [tco, setTco] = useState<{
    tier1_serverless: TierTCOEstimate;
    tier2_enterprise: TierTCOEstimate;
  } | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [familyFilter, setFamilyFilter] = useState<"gemini4" | "all">("gemini4");

  // Expose all 4 Gemini 4 models, Anthropic Claude Opus 5.5, and legacy Gemini 2.5 models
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

  const sortedRows = useMemo(() => {
    const rows = [...(summary?.rows ?? [])];
    const familyRank = (mid: string) =>
      mid.startsWith("gemini-4") ? 0 : mid.startsWith("claude-") ? 1 : 2;
    rows.sort((a, b) => {
      const fr = familyRank(a.synthesis_model) - familyRank(b.synthesis_model);
      if (fr !== 0) return fr;
      const pr = a.pack_id.localeCompare(b.pack_id);
      if (pr !== 0) return pr;
      return a.engine_id === "adk_self_correcting_loop" ? -1 : 1;
    });
    return rows;
  }, [summary]);

  const gemini4Recordings = useMemo(
    () =>
      sortedRows
        .filter(
          (r) => r.synthesis_model.startsWith("gemini-4") || r.synthesis_model.startsWith("claude-")
        )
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
      monthly_queries: monthlyQueries,
      synthesis_model: tcoModel,
      enable_tier2_governance: enableTier2Gov,
    })
      .then((res) => {
        if (!cancelled) setTco(res);
      })
      .catch(() => {
        // Keep previous estimate
      });
    return () => {
      cancelled = true;
    };
  }, [pack, monthlyQueries, tcoModel, enableTier2Gov]);

  const handleExportCsv = () => {
    const headers = [
      "Pack",
      "Engine",
      "Synthesis Model",
      "Independent Judge",
      "Runs",
      "SQL Valid Rate",
      "Anti-Fan-Out Pass",
      "Numeric Groundedness",
      "Composite Score",
      "Avg Iterations",
      "Avg Latency (ms)",
      "Avg Scan Bytes",
      "Avg Engine Cost (USD)",
      "Avg Judge Cost (USD)",
    ];
    const body = visibleRows.map((r) => [
      r.pack_id,
      r.engine_id,
      r.synthesis_model,
      r.judge_model,
      r.runs,
      formatPercent(r.sql_valid_rate),
      formatPercent(r.anti_fanout_pass_rate),
      formatPercent(r.avg_numeric_groundedness),
      formatPercent(r.avg_composite_score),
      r.avg_iterations,
      r.avg_latency_ms,
      r.avg_bytes_processed,
      r.avg_engine_cost_usd.toFixed(4),
      r.avg_judge_cost_usd.toFixed(4),
    ]);
    const csv = buildCsvDocument(headers, body);
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `lakehouse-mlops-executive-brief-${pack?.pack_id ?? "all"}.csv`;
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
            with Gemini 4 + Anthropic Claude Opus 5.5 monthly GCP TCO estimation and formula-safe CSV export.
          </p>
        </div>
        <div className="row-wrap">
          <button type="button" className="btn btn-sm" onClick={reloadBenchmarks} disabled={loading}>
            <RefreshCw size={14} aria-hidden="true" />
            Refresh Leaderboard
          </button>
          <button type="button" className="btn btn-primary btn-sm" onClick={handleExportCsv}>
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
                  <th>SQL Valid</th>
                  <th>Anti-Fan-Out</th>
                  <th>Grounded</th>
                  <th>Composite</th>
                  <th>Avg Iters</th>
                  <th>Avg Latency</th>
                  <th>Avg Scan</th>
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
                          r.engine_id === "adk_self_correcting_loop" ? "badge-verified" : ""
                        }`}
                      >
                        {r.engine_id === "adk_self_correcting_loop"
                          ? "ADK LoopAgent"
                          : "Single-Shot Baseline"}
                      </span>
                    </td>
                    <td>
                      <div className="mono">{r.synthesis_model}</div>
                      <div className="stage-sub">Judge: {r.judge_model}</div>
                    </td>
                    <td>{r.runs}</td>
                    <td>{formatPercent(r.sql_valid_rate)}</td>
                    <td>{formatPercent(r.anti_fanout_pass_rate)}</td>
                    <td>{formatPercent(r.avg_numeric_groundedness)}</td>
                    <td>
                      <strong>{formatPercent(r.avg_composite_score)}</strong>
                    </td>
                    <td>{r.avg_iterations.toFixed(1)}</td>
                    <td>{formatDurationMs(r.avg_latency_ms)}</td>
                    <td className="mono">{formatBytes(r.avg_bytes_processed)}</td>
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
              No live benchmark recordings stored yet. Run{" "}
              <code className="mono">scripts/record_live_benchmarks.py</code> to populate verified
              Gemini 4 benchmark rows.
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
                {formatUsd(activeTcoSpec.output_cost_per_1m_usd)} out per 1M ·{" "}
                {activeTcoSpec.location}
              </span>
            )}
            {pack && (
              <span className="badge">
                Manual Baseline: {formatUsd(pack.manual_baseline_cost_usd)} / deep-dive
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
            <label className="control-label" htmlFor="queries-slider">
              Monthly Analytics &amp; Forecast Runs:{" "}
              <strong>{monthlyQueries.toLocaleString("en-US")}</strong>
            </label>
            <input
              id="queries-slider"
              type="range"
              min={100}
              max={25000}
              step={100}
              value={monthlyQueries}
              onChange={(e) => setMonthlyQueries(Number(e.target.value))}
            />
          </div>

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={enableTier2Gov}
              onChange={(e) => setEnableTier2Gov(e.target.checked)}
            />
            Include Tier-2 Governance (Dataplex Universal Catalog + Vertex Pipelines/Monitoring)
          </label>
        </div>

        {tco && (
          <div className="two-col">
            {[tco.tier1_serverless, tco.tier2_enterprise].map((tier, idx) => (
              <div key={tier.tier_name} className="option-card">
                <div className="row-between">
                  <strong>{tier.tier_name}</strong>
                  <span className={`badge ${idx === 0 ? "badge-verified" : "badge-info"}`}>
                    {tier.roi_multiple}× ROI
                  </span>
                </div>
                <div className="tco-row">
                  <span>Vertex AI LoopAgent Reasoning ({tcoModel})</span>
                  <span className="mono">{formatUsd(tier.ai_reasoning_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>BigQuery SQL, BigLake Parquet &amp; BQML</span>
                  <span className="mono">{formatUsd(tier.lakehouse_bq_ml_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>Cloud Run, CT Workflows &amp; Governance</span>
                  <span className="mono">{formatUsd(tier.hosting_and_ct_governance_usd)}</span>
                </div>
                <div className="tco-row tco-row-strong">
                  <span>Total Monthly Cloud Cost</span>
                  <span className="mono">{formatUsd(tier.total_monthly_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>Effective Cost per Analytical Query</span>
                  <span className="mono">{formatUsd(tier.cost_per_query_usd)}</span>
                </div>
                <div className="tco-row">
                  <span>Manual SQL Backlog Baseline</span>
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
