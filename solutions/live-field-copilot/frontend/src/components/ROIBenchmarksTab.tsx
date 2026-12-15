import { useEffect, useState } from "react";
import { BarChart3, Calculator, RefreshCw } from "lucide-react";
import { estimateTCO, fetchBenchmarksSummary } from "../api";
import type {
  BenchmarkSummary,
  RuntimeConfig,
  TCOEstimateRequest,
  TCOEstimateResponse,
} from "../types";
import { ROICostBarSVG } from "./ROICostBarSVG";

interface Props {
  config: RuntimeConfig;
}

export function ROIBenchmarksTab({ config }: Props) {
  const [req, setReq] = useState<TCOEstimateRequest>({
    synthesis_model: config.default_synthesis_model,
    monthly_jobs: 1000,
    avg_live_minutes_per_job: 10,
    truck_roll_cost_usd: 650,
    repeat_dispatch_avoidance_rate: 0.12,
    include_tier2_enterprise: true,
  });
  const [tco, setTco] = useState<TCOEstimateResponse | null>(null);
  const [tcoError, setTcoError] = useState<string>("");
  const [benchmarks, setBenchmarks] = useState<BenchmarkSummary | null>(null);
  const [bmError, setBmError] = useState<string>("");

  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const res = await estimateTCO(req);
        if (active) {
          setTco(res);
          setTcoError("");
        }
      } catch (err) {
        if (active) setTcoError(err instanceof Error ? err.message : String(err));
      }
    }, 120);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [req]);

  const loadBenchmarks = async () => {
    try {
      const res = await fetchBenchmarksSummary();
      setBenchmarks(res);
      setBmError("");
    } catch (err) {
      setBmError(err instanceof Error ? err.message : String(err));
    }
  };

  useEffect(() => {
    void loadBenchmarks();
  }, []);

  return (
    <div className="stack-lg">
      <section className="card stack-md">
        <div>
          <h2 className="card-title">
            <Calculator size={16} /> Monthly GCP TCO &amp; Repeat Truck-Roll Avoidance ROI Modeler
          </h2>
          <p className="card-subtitle">
            Models Vertex AI Gemini Live API bidirectional audio/video + Google ADK 2.16 frame-tap safety verification + Cloud Run WebSockets + BigQuery/Firestore data plane against avoided repeat truck rolls.
          </p>
        </div>

        <div className="grid-5">
          <div>
            <label className="field-label" htmlFor="tco-model">Safety Vision Model</label>
            <select
              id="tco-model"
              className="select"
              value={req.synthesis_model}
              onChange={(e) => setReq({ ...req, synthesis_model: e.target.value })}
            >
              {config.tco_model_ids.map((mid) => (
                <option key={mid} value={mid}>{mid}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="field-label" htmlFor="tco-jobs">Monthly Field Jobs</label>
            <input
              id="tco-jobs"
              type="number"
              min={10}
              max={500000}
              step={50}
              className="input"
              value={req.monthly_jobs}
              onChange={(e) => setReq({ ...req, monthly_jobs: Math.max(10, Number(e.target.value) || 10) })}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="tco-mins">Avg Live Min / Job</label>
            <input
              id="tco-mins"
              type="number"
              min={1}
              max={60}
              step={1}
              className="input"
              value={req.avg_live_minutes_per_job}
              onChange={(e) =>
                setReq({ ...req, avg_live_minutes_per_job: Math.max(1, Math.min(60, Number(e.target.value) || 1)) })
              }
            />
          </div>
          <div>
            <label className="field-label" htmlFor="tco-roll">Truck-Roll Cost ($)</label>
            <input
              id="tco-roll"
              type="number"
              min={100}
              max={5000}
              step={25}
              className="input"
              value={req.truck_roll_cost_usd}
              onChange={(e) => setReq({ ...req, truck_roll_cost_usd: Math.max(100, Number(e.target.value) || 100) })}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="tco-rate">Avoidance Rate (%)</label>
            <input
              id="tco-rate"
              type="number"
              min={1}
              max={60}
              step={1}
              className="input"
              value={Math.round(req.repeat_dispatch_avoidance_rate * 100)}
              onChange={(e) =>
                setReq({
                  ...req,
                  repeat_dispatch_avoidance_rate: Math.max(0.01, Math.min(0.6, (Number(e.target.value) || 1) / 100)),
                })
              }
            />
          </div>
        </div>

        <label className="row-wrap muted">
          <input
            type="checkbox"
            checked={req.include_tier2_enterprise}
            onChange={(e) => setReq({ ...req, include_tier2_enterprise: e.target.checked })}
          />
          Include Tier-2 Enterprise security add-on (Global ALB + Cloud IAP + high-volume Model Armor)
        </label>

        {tcoError && <div className="notice-box notice-error">{tcoError}</div>}

        {tco && (
          <>
            <div className="grid-4">
              <div className="kpi-box kpi-accent">
                <div className="kpi-label">Tier-1 Monthly GCP</div>
                <div className="kpi-value">${tco.tier1_monthly_gcp_usd.toLocaleString()}</div>
                <div className="muted">${tco.cost_per_job_tier1_usd.toFixed(3)} / job</div>
              </div>
              <div className="kpi-box kpi-sage">
                <div className="kpi-label">Monthly Roll Savings</div>
                <div className="kpi-value">${tco.monthly_truck_roll_savings_usd.toLocaleString()}</div>
                <div className="muted">{tco.avoided_truck_rolls_per_month} avoided rolls/mo</div>
              </div>
              <div className="kpi-box kpi-sage">
                <div className="kpi-label">Annual Net Savings</div>
                <div className="kpi-value">${tco.annual_net_savings_usd.toLocaleString()}</div>
                <div className="muted">Tier-1 serverless baseline</div>
              </div>
              <div className="kpi-box kpi-sage">
                <div className="kpi-label">Direct ROI Multiple</div>
                <div className="kpi-value">{tco.direct_roi_multiple.toFixed(1)}×</div>
                <div className="muted">Excl. OSHA/EPA fine avoidance</div>
              </div>
            </div>

            <ROICostBarSVG
              monthlySavingsUsd={tco.monthly_truck_roll_savings_usd}
              tier1MonthlyUsd={tco.tier1_monthly_gcp_usd}
              tier2MonthlyUsd={tco.tier2_monthly_gcp_usd}
            />

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Tier-1 / mo</th>
                    <th>Tier-1 / job</th>
                    <th>Tier-2 / mo</th>
                    <th>Tier-2 / job</th>
                    <th>Direct ROI</th>
                    <th>Annual Net Savings</th>
                  </tr>
                </thead>
                <tbody>
                  {tco.model_comparison.map((row) => (
                    <tr
                      key={row.synthesis_model}
                      className={row.synthesis_model === req.synthesis_model ? "row-highlight" : ""}
                    >
                      <td className="mono">{row.synthesis_model}</td>
                      <td>${row.tier1_monthly_gcp_usd.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
                      <td className="mono">${row.cost_per_job_tier1_usd.toFixed(4)}</td>
                      <td>${row.tier2_monthly_gcp_usd.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
                      <td className="mono">${row.cost_per_job_tier2_usd.toFixed(4)}</td>
                      <td className="mono">{row.direct_roi_multiple.toFixed(1)}×</td>
                      <td>${row.annual_net_savings_usd.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </section>

      <section className="card stack-md">
        <div className="row-between">
          <div>
            <h2 className="card-title">
              <BarChart3 size={16} /> Independent Benchmark Leaderboard (Live-Recorded Fixtures)
            </h2>
            <p className="card-subtitle">
              Aggregated from identifier-scrubbed live Gemini 4 + Vertex AI GenAI Evaluation recordings under <span className="mono">data/recordings/</span> with transparent split Engine $ vs. Judge $ accounting.
            </p>
          </div>
          <div className="row-wrap">
            {benchmarks && (
              <span className={benchmarks.recordings_count >= benchmarks.expected_recordings ? "pill pill-sage" : "pill pill-ochre"}>
                {benchmarks.recordings_count} / {benchmarks.expected_recordings} fixtures recorded
              </span>
            )}
            <button type="button" className="btn btn-sm" onClick={() => void loadBenchmarks()}>
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        </div>

        {bmError && <div className="notice-box notice-error">{bmError}</div>}

        {benchmarks && benchmarks.total_runs > 0 ? (
          <>
            <div className="grid-4">
              <div className="kpi-box kpi-sage">
                <div className="kpi-label">ADK Hazard Accuracy</div>
                <div className="kpi-value">
                  {(benchmarks.adk_summary.hazard_accuracy * 100).toFixed(1)}%
                </div>
                <div className="muted">
                  vs {(benchmarks.baseline_summary.hazard_accuracy * 100).toFixed(1)}% baseline
                </div>
              </div>
              <div className="kpi-box kpi-sage">
                <div className="kpi-label">ADK Citation Precision</div>
                <div className="kpi-value">
                  {(benchmarks.adk_summary.citation_precision * 100).toFixed(1)}%
                </div>
                <div className="muted">
                  vs {(benchmarks.baseline_summary.citation_precision * 100).toFixed(1)}% baseline
                </div>
              </div>
              <div className="kpi-box kpi-sage">
                <div className="kpi-label">ADK Composite Score</div>
                <div className="kpi-value">
                  {benchmarks.adk_summary.avg_composite_score.toFixed(3)}
                </div>
                <div className="muted">
                  vs {benchmarks.baseline_summary.avg_composite_score.toFixed(3)} baseline
                </div>
              </div>
              <div className="kpi-box">
                <div className="kpi-label">ADK Avg Engine $</div>
                <div className="kpi-value">
                  ${benchmarks.adk_summary.avg_engine_cost_usd.toFixed(4)}
                </div>
                <div className="muted">
                  Judge: ${benchmarks.adk_summary.avg_judge_cost_usd.toFixed(4)}
                </div>
              </div>
            </div>

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Pack</th>
                    <th>Engine</th>
                    <th>Model / Judge</th>
                    <th>Runs</th>
                    <th>Hazard Acc.</th>
                    <th>Cite Prec.</th>
                    <th>Safety Rate</th>
                    <th>Avg BBoxes</th>
                    <th>Composite</th>
                    <th>Engine $</th>
                    <th>Judge $</th>
                  </tr>
                </thead>
                <tbody>
                  {benchmarks.rows.map((r) => (
                    <tr
                      key={`${r.pack_id}-${r.engine_id}`}
                      className={r.engine_id === "adk_live_safety_copilot" ? "row-highlight" : ""}
                    >
                      <td className="mono">{r.pack_id}</td>
                      <td className="mono">{r.engine_id}</td>
                      <td className="mono">
                        {r.synthesis_model} / {r.judge_model}
                      </td>
                      <td>{r.runs}</td>
                      <td>{(r.hazard_accuracy * 100).toFixed(0)}%</td>
                      <td>{(r.citation_precision * 100).toFixed(0)}%</td>
                      <td>{(r.safety_compliance_rate * 100).toFixed(0)}%</td>
                      <td>{r.avg_bbox_citations.toFixed(1)}</td>
                      <td className="mono">{r.avg_composite_score.toFixed(3)}</td>
                      <td className="mono">${r.avg_engine_cost_usd.toFixed(4)}</td>
                      <td className="mono">${r.avg_judge_cost_usd.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <div className="notice-box">
            No live-recorded Replay benchmark fixtures are stored yet. Run{" "}
            <span className="mono">scripts/record_live_benchmarks.py</span> to populate all 24 genuine Vertex AI Gemini 4 + GenAI Evaluation fixtures.
          </div>
        )}
      </section>
    </div>
  );
}
