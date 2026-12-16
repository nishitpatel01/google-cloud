import { useCallback, useEffect, useState } from "react";
import { BarChart3, RefreshCw } from "lucide-react";
import { estimateTCO, fetchBenchmarks } from "../api";
import type {
  BenchmarkSummaryResponse,
  RuntimeConfig,
  TCOEstimateRequest,
  TCOEstimateResponse,
} from "../types";
import { ROICostBarSVG } from "./ROICostBarSVG";

interface Props {
  config: RuntimeConfig;
}

const DEFAULT_REQ: TCOEstimateRequest = {
  synthesis_model: "gemini-4-hydrogen",
  fleet_size: 25,
  operating_days_per_month: 22,
  avg_miles_per_vehicle_day: 100,
  avg_stops_per_vehicle_day: 8,
  cost_per_mile_usd: 0.7,
  hourly_labor_rate_usd: 45,
  mileage_reduction_pct: 0.13,
  overtime_min_saved_per_vehicle_day: 12,
  include_tier2_enterprise: true,
};

export function ROIBenchmarksTab({ config }: Props) {
  const [req, setReq] = useState<TCOEstimateRequest>({
    ...DEFAULT_REQ,
    synthesis_model: config.default_synthesis_model,
  });
  const [estimate, setEstimate] = useState<TCOEstimateResponse | null>(null);
  const [matrix, setMatrix] = useState<TCOEstimateResponse[]>([]);
  const [benchmarks, setBenchmarks] = useState<BenchmarkSummaryResponse | null>(null);
  const [error, setError] = useState("");

  const refreshTco = useCallback(async (nextReq: TCOEstimateRequest) => {
    try {
      const data = await estimateTCO(nextReq);
      setEstimate(data.estimate);
      setMatrix(data.matrix);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  const refreshBenchmarks = useCallback(async () => {
    try {
      setBenchmarks(await fetchBenchmarks());
    } catch {
      // keep existing benchmarks
    }
  }, []);

  useEffect(() => {
    void refreshTco(req);
  }, [req, refreshTco]);

  useEffect(() => {
    void refreshBenchmarks();
  }, [refreshBenchmarks]);

  const modelName = (id: string) =>
    config.models.find((m) => m.model_id === id)?.display_name.split(" (")[0] ?? id;

  return (
    <div className="stack-md">
      <div className="card stack-md">
        <div className="row-between">
          <div>
            <h2 className="card-title">
              <BarChart3 size={16} /> Fleet Mileage &amp; Overtime ROI Modeler · 5-Model GCP TCO
            </h2>
            <p className="muted">
              Compares monthly Tier-1 Serverless vs. Tier-2 Enterprise (Route Optimization API + ALB/IAP) across strictly Gemini 4 + Anthropic Claude Opus 5.5.
            </p>
          </div>
          <span className="pill pill-sage">Tier-1 Idle: $0–$2/mo</span>
        </div>

        <div className="kpi-grid">
          <div>
            <label className="section-label" htmlFor="roi-fleet">
              Fleet Size: {req.fleet_size} vehicles
            </label>
            <input
              id="roi-fleet"
              type="range"
              min={5}
              max={250}
              step={5}
              className="range-input"
              value={req.fleet_size}
              onChange={(e) => setReq({ ...req, fleet_size: Number(e.target.value) })}
            />
          </div>
          <div>
            <label className="section-label" htmlFor="roi-miles">
              Miles / Vehicle / Day: {req.avg_miles_per_vehicle_day}
            </label>
            <input
              id="roi-miles"
              type="range"
              min={30}
              max={300}
              step={10}
              className="range-input"
              value={req.avg_miles_per_vehicle_day}
              onChange={(e) => setReq({ ...req, avg_miles_per_vehicle_day: Number(e.target.value) })}
            />
          </div>
          <div>
            <label className="section-label" htmlFor="roi-red">
              Mileage Reduction: {(req.mileage_reduction_pct * 100).toFixed(0)}%
            </label>
            <input
              id="roi-red"
              type="range"
              min={5}
              max={30}
              step={1}
              className="range-input"
              value={Math.round(req.mileage_reduction_pct * 100)}
              onChange={(e) => setReq({ ...req, mileage_reduction_pct: Number(e.target.value) / 100 })}
            />
          </div>
          <div>
            <label className="section-label" htmlFor="roi-ot">
              Overtime Saved / Veh / Day: {req.overtime_min_saved_per_vehicle_day}m
            </label>
            <input
              id="roi-ot"
              type="range"
              min={0}
              max={45}
              step={3}
              className="range-input"
              value={req.overtime_min_saved_per_vehicle_day}
              onChange={(e) => setReq({ ...req, overtime_min_saved_per_vehicle_day: Number(e.target.value) })}
            />
          </div>
        </div>

        <div className="kpi-grid">
          <div>
            <label className="section-label" htmlFor="roi-cpm">Cost per Mile (USD)</label>
            <input
              id="roi-cpm"
              type="number"
              step={0.05}
              min={0.1}
              max={5}
              className="input"
              value={req.cost_per_mile_usd}
              onChange={(e) => setReq({ ...req, cost_per_mile_usd: Number(e.target.value) || 0.7 })}
            />
          </div>
          <div>
            <label className="section-label" htmlFor="roi-rate">Hourly Labor Rate (USD)</label>
            <input
              id="roi-rate"
              type="number"
              step={1}
              min={15}
              max={200}
              className="input"
              value={req.hourly_labor_rate_usd}
              onChange={(e) => setReq({ ...req, hourly_labor_rate_usd: Number(e.target.value) || 45 })}
            />
          </div>
          <div>
            <label className="section-label" htmlFor="roi-days">Operating Days / Month</label>
            <input
              id="roi-days"
              type="number"
              min={10}
              max={31}
              className="input"
              value={req.operating_days_per_month}
              onChange={(e) => setReq({ ...req, operating_days_per_month: Number(e.target.value) || 22 })}
            />
          </div>
          <div>
            <label className="section-label" htmlFor="roi-model">Highlighted Model</label>
            <select
              id="roi-model"
              className="select"
              value={req.synthesis_model}
              onChange={(e) => setReq({ ...req, synthesis_model: e.target.value })}
            >
              {config.tco_model_ids.map((id) => (
                <option key={id} value={id}>
                  {modelName(id)}
                </option>
              ))}
            </select>
          </div>
        </div>

        {error && <div className="notice-box notice-error">{error}</div>}

        {estimate && (
          <>
            <div className="kpi-grid">
              <div className="kpi-tile">
                <div className="kpi-label">Monthly Fleet Savings</div>
                <div className="kpi-value">
                  ${estimate.monthly_total_savings_usd.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </div>
                <div className="kpi-sub">
                  {estimate.monthly_miles_saved.toLocaleString()} mi + {estimate.monthly_overtime_hours_saved} OT hrs
                </div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Annual Net Savings</div>
                <div className="kpi-value">
                  ${estimate.annual_net_savings_usd.toLocaleString(undefined, { maximumFractionDigits: 0 })}
                </div>
                <div className="kpi-sub">After Tier-1 GCP spend (${estimate.tier1_monthly_gcp_usd.toFixed(2)}/mo)</div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Direct ROI Multiple</div>
                <div className="kpi-value">{estimate.direct_roi_multiple.toFixed(1)}×</div>
                <div className="kpi-sub">{estimate.monthly_optimizations} optimization runs/mo</div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Estimated CO₂ Avoided</div>
                <div className="kpi-value">{estimate.estimated_co2_kg_saved_per_month.toLocaleString()} kg</div>
                <div className="kpi-sub">Per month (EPA 0.404 kg/mi factor)</div>
              </div>
            </div>

            <ROICostBarSVG
              monthlySavingsUsd={estimate.monthly_total_savings_usd}
              tier1MonthlyUsd={estimate.tier1_monthly_gcp_usd}
              tier2MonthlyUsd={estimate.tier2_monthly_gcp_usd}
            />
          </>
        )}
      </div>

      {matrix.length > 0 && (
        <div className="card">
          <h3 className="card-title">5-Model Monthly GCP TCO Matrix (Gemini 4 + Claude Opus 5.5)</h3>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>Gemini / LLM</th>
                  <th>Maps Platform</th>
                  <th>Tier-1 Total / mo</th>
                  <th>Tier-1 / Run</th>
                  <th>Tier-2 Total / mo</th>
                  <th>Direct ROI (T1)</th>
                </tr>
              </thead>
              <tbody>
                {matrix.map((row) => (
                  <tr
                    key={row.synthesis_model}
                    className={row.synthesis_model === req.synthesis_model ? "row-highlight" : ""}
                  >
                    <td>
                      <strong>{modelName(row.synthesis_model)}</strong>
                      <div className="mono muted">{row.synthesis_model}</div>
                    </td>
                    <td className="mono">${(row.breakdown.gemini4_adk_usd ?? 0).toFixed(2)}</td>
                    <td className="mono">${(row.breakdown.google_maps_platform_usd ?? 0).toFixed(2)}</td>
                    <td className="mono">${row.tier1_monthly_gcp_usd.toFixed(2)}</td>
                    <td className="mono">${row.cost_per_optimization_tier1_usd.toFixed(4)}</td>
                    <td className="mono">${row.tier2_monthly_gcp_usd.toFixed(2)}</td>
                    <td className="mono">{row.direct_roi_multiple.toFixed(1)}×</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card stack-sm">
        <div className="row-between">
          <h3 className="card-title">
            Live-Recorded Benchmark Leaderboard ({benchmarks?.total_runs ?? 0} Runs)
          </h3>
          <button type="button" className="btn btn-sm" onClick={() => void refreshBenchmarks()}>
            <RefreshCw size={12} /> Refresh
          </button>
        </div>
        {!benchmarks || benchmarks.rows.length === 0 ? (
          <div className="muted">
            No recorded benchmark fixtures in <code>data/recordings/</code> yet. Run{" "}
            <code>scripts/record_live_benchmarks.py</code> in Phase 4 to populate all 24 live-executed runs.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Pack</th>
                  <th>Engine</th>
                  <th>State Acc</th>
                  <th>Cite Prec</th>
                  <th>Safety</th>
                  <th>Maps Cites</th>
                  <th>Avg Miles Saved</th>
                  <th>Composite</th>
                  <th>Engine $</th>
                  <th>Judge $</th>
                </tr>
              </thead>
              <tbody>
                {benchmarks.rows.map((r) => (
                  <tr
                    key={`${r.pack_id}-${r.engine_id}`}
                    className={r.engine_id === "adk_maps_fleet_optimizer" ? "row-highlight" : ""}
                  >
                    <td>{r.pack_id}</td>
                    <td>{r.engine_id === "adk_maps_fleet_optimizer" ? "ADK 2.16 Optimizer" : "Single-Shot Baseline"}</td>
                    <td className="mono">{(r.state_accuracy * 100).toFixed(1)}%</td>
                    <td className="mono">{(r.citation_precision * 100).toFixed(1)}%</td>
                    <td className="mono">{(r.safety_compliance_rate * 100).toFixed(1)}%</td>
                    <td className="mono">{r.avg_maps_citations.toFixed(2)}</td>
                    <td className="mono">{r.avg_miles_saved.toFixed(2)} mi</td>
                    <td className="mono">{r.avg_composite_score.toFixed(3)}</td>
                    <td className="mono">${r.avg_engine_cost_usd.toFixed(5)}</td>
                    <td className="mono">${r.avg_judge_cost_usd.toFixed(5)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
