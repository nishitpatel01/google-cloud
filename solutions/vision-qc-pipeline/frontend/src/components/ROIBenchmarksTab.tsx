import { useCallback, useEffect, useState } from "react";
import { BarChart3, RefreshCw } from "lucide-react";
import { estimateTCO, fetchBenchmarks } from "../api";
import type { BenchmarkSummaryResponse, TCOEstimateRequest, TCOEstimateResponse } from "../types";
import { ROICostBarSVG } from "./ROICostBarSVG";

interface Props {
  tcoModelIds: string[];
  defaultModel: string;
}

export function ROIBenchmarksTab({ tcoModelIds, defaultModel }: Props) {
  const [bench, setBench] = useState<BenchmarkSummaryResponse | null>(null);
  const [req, setReq] = useState<TCOEstimateRequest>({
    synthesis_model: defaultModel || "gemini-4-hydrogen",
    images_per_month: 25000,
    bad_frame_reject_pct: 0.08,
    manual_seconds_per_image: 12,
    inspector_hourly_rate_usd: 32,
    escaped_batches_per_year: 12,
    avg_scrap_cost_per_batch_usd: 12500,
    detection_catch_rate_pct: 0.75,
    include_tier2_dataflow: true,
  });
  const [matrix, setMatrix] = useState<TCOEstimateResponse[]>([]);

  const loadBench = useCallback(async () => {
    try {
      setBench(await fetchBenchmarks());
    } catch {
      // keep existing
    }
  }, []);

  useEffect(() => {
    void loadBench();
  }, [loadBench]);

  useEffect(() => {
    if (defaultModel) {
      setReq((prev) => ({ ...prev, synthesis_model: defaultModel }));
    }
  }, [defaultModel]);

  useEffect(() => {
    const models = tcoModelIds.length > 0 ? tcoModelIds : ["gemini-4-hydrogen"];
    let active = true;
    (async () => {
      try {
        const results = await Promise.all(
          models.map((m) => estimateTCO({ ...req, synthesis_model: m }))
        );
        if (active) setMatrix(results);
      } catch {
        // ignore transient error
      }
    })();
    return () => {
      active = false;
    };
  }, [req, tcoModelIds]);

  const activeEstimate = matrix.find((m) => m.synthesis_model === req.synthesis_model) ?? matrix[0] ?? null;

  return (
    <div className="stack-md">
      <section className="card stack-sm">
        <div className="row-between">
          <h2 className="card-title">
            <BarChart3 size={16} /> Recorded Benchmark Leaderboard (Split Engine · Vision · Judge $)
          </h2>
          <button type="button" className="btn btn-sm" onClick={loadBench}>
            <RefreshCw size={13} /> Refresh
          </button>
        </div>
        {!bench || bench.total_runs === 0 ? (
          <div className="notice-box muted">
            No live-recorded benchmark fixtures under <code className="mono">data/recordings/</code> yet. Run{" "}
            <code className="mono">scripts/record_live_benchmarks.py</code> in Phase 4 to populate all 24
            live runs (12 scenarios &times; 2 engines).
          </div>
        ) : (
          <>
            <div className="kpi-grid">
              <div className="kpi-tile">
                <div className="kpi-label">State Accuracy</div>
                <div className="kpi-value">
                  {(bench.adk_summary.state_accuracy * 100).toFixed(0)}% vs{" "}
                  {(bench.baseline_summary.state_accuracy * 100).toFixed(0)}%
                </div>
                <div className="kpi-sub">ADK vs Baseline ({bench.total_runs} runs)</div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Citation Precision</div>
                <div className="kpi-value">
                  {(bench.adk_summary.citation_precision * 100).toFixed(0)}% vs{" "}
                  {(bench.baseline_summary.citation_precision * 100).toFixed(0)}%
                </div>
                <div className="kpi-sub">Verified [FAA/OSHA/FTC/FDA/FHWA]</div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Vertex Eval Composite</div>
                <div className="kpi-value">
                  {bench.adk_summary.avg_composite_score.toFixed(3)} vs{" "}
                  {bench.baseline_summary.avg_composite_score.toFixed(3)}
                </div>
                <div className="kpi-sub">Mean IoU {bench.adk_summary.avg_mean_bbox_iou.toFixed(3)}</div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Avg ADK Cost / Run</div>
                <div className="kpi-value mono">
                  ${(bench.adk_summary.avg_engine_cost_usd + bench.adk_summary.avg_vision_cost_usd).toFixed(5)}
                </div>
                <div className="kpi-sub">
                  Judge ${bench.adk_summary.avg_judge_cost_usd.toFixed(5)}
                </div>
              </div>
            </div>
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Pack</th>
                    <th>Engine</th>
                    <th>Runs</th>
                    <th>State Acc</th>
                    <th>Safety</th>
                    <th>Cite Prec</th>
                    <th>IoU</th>
                    <th>Composite</th>
                    <th>LLM $</th>
                    <th>Vision $</th>
                    <th>Judge $</th>
                  </tr>
                </thead>
                <tbody>
                  {bench.rows.map((r) => (
                    <tr
                      key={`${r.pack_id}-${r.engine_id}`}
                      className={r.engine_id === "adk_vision_qc_pipeline" ? "row-highlight" : ""}
                    >
                      <td className="mono">{r.pack_id}</td>
                      <td className="mono">{r.engine_id}</td>
                      <td>{r.runs}</td>
                      <td>{(r.state_accuracy * 100).toFixed(0)}%</td>
                      <td>{(r.safety_compliance_rate * 100).toFixed(0)}%</td>
                      <td>{(r.citation_precision * 100).toFixed(0)}%</td>
                      <td className="mono">{r.avg_mean_bbox_iou.toFixed(3)}</td>
                      <td className="mono">{r.avg_composite_score.toFixed(3)}</td>
                      <td className="mono">${r.avg_engine_cost_usd.toFixed(5)}</td>
                      <td className="mono">${r.avg_vision_cost_usd.toFixed(4)}</td>
                      <td className="mono">${r.avg_judge_cost_usd.toFixed(5)}</td>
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
          <h2 className="card-title">Interactive Scrap / OOS / Labor ROI &amp; 5-Model TCO Modeler</h2>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={req.include_tier2_dataflow}
              onChange={(e) => setReq((p) => ({ ...p, include_tier2_dataflow: e.target.checked }))}
            />
            Include Tier-2 Dataflow Flex overhead
          </label>
        </div>

        <div className="form-grid">
          <label className="stack-xs">
            <span className="section-label">Images / Month: {req.images_per_month.toLocaleString()}</span>
            <input
              type="range"
              className="range-input"
              min={1000}
              max={250000}
              step={1000}
              value={req.images_per_month}
              onChange={(e) => setReq((p) => ({ ...p, images_per_month: Number(e.target.value) }))}
            />
          </label>
          <label className="stack-xs">
            <span className="section-label">
              Pre-Gate Bad Frame Reject: {Math.round(req.bad_frame_reject_pct * 100)}%
            </span>
            <input
              type="range"
              className="range-input"
              min={0}
              max={0.35}
              step={0.01}
              value={req.bad_frame_reject_pct}
              onChange={(e) => setReq((p) => ({ ...p, bad_frame_reject_pct: Number(e.target.value) }))}
            />
          </label>
          <label className="stack-xs">
            <span className="section-label">Escaped Batches / Year: {req.escaped_batches_per_year}</span>
            <input
              type="range"
              className="range-input"
              min={1}
              max={60}
              step={1}
              value={req.escaped_batches_per_year}
              onChange={(e) => setReq((p) => ({ ...p, escaped_batches_per_year: Number(e.target.value) }))}
            />
          </label>
          <label className="stack-xs">
            <span className="section-label">
              Avg Scrap / Recall Cost: ${req.avg_scrap_cost_per_batch_usd.toLocaleString()}
            </span>
            <input
              type="range"
              className="range-input"
              min={1000}
              max={100000}
              step={500}
              value={req.avg_scrap_cost_per_batch_usd}
              onChange={(e) =>
                setReq((p) => ({ ...p, avg_scrap_cost_per_batch_usd: Number(e.target.value) }))
              }
            />
          </label>
        </div>

        {activeEstimate && (
          <>
            <div className="kpi-grid">
              <div className="kpi-tile">
                <div className="kpi-label">Tier-1 Serverless / Mo</div>
                <div className="kpi-value mono">${activeEstimate.tier1_total_monthly_usd.toFixed(2)}</div>
                <div className="kpi-sub">
                  ${activeEstimate.tier1_cost_per_image_usd.toFixed(5)}/image
                </div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Tier-2 Dataflow / Mo</div>
                <div className="kpi-value mono">${activeEstimate.tier2_total_monthly_usd.toFixed(2)}</div>
                <div className="kpi-sub">+${activeEstimate.tier2_dataflow_overhead_usd.toFixed(2)} Flex</div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Annual Net Savings</div>
                <div className="kpi-value">
                  ${Math.round(activeEstimate.annual_net_savings_usd).toLocaleString()}
                </div>
                <div className="kpi-sub">
                  Labor ${activeEstimate.monthly_labor_savings_usd.toFixed(0)} + Scrap $
                  {activeEstimate.monthly_scrap_avoided_usd.toFixed(0)}/mo
                </div>
              </div>
              <div className="kpi-tile">
                <div className="kpi-label">Direct ROI Multiple</div>
                <div className="kpi-value">{activeEstimate.direct_roi_multiple.toFixed(1)}&times;</div>
                <div className="kpi-sub">{activeEstimate.synthesis_model}</div>
              </div>
            </div>

            <ROICostBarSVG
              monthlySavingsUsd={activeEstimate.monthly_total_savings_usd}
              tier1MonthlyUsd={activeEstimate.tier1_total_monthly_usd}
              tier2MonthlyUsd={activeEstimate.tier2_total_monthly_usd}
            />
          </>
        )}

        {matrix.length > 0 && (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th>LLM / Mo</th>
                  <th>Cloud Vision / Mo</th>
                  <th>Tier-1 Total / Mo</th>
                  <th>Tier-2 Total / Mo</th>
                  <th>Cost / Image</th>
                  <th>ROI</th>
                </tr>
              </thead>
              <tbody>
                {matrix.map((row) => (
                  <tr
                    key={row.synthesis_model}
                    className={row.synthesis_model === req.synthesis_model ? "row-highlight" : ""}
                  >
                    <td className="mono">{row.synthesis_model}</td>
                    <td className="mono">${row.llm_monthly_usd.toFixed(2)}</td>
                    <td className="mono">${row.vision_api_monthly_usd.toFixed(2)}</td>
                    <td className="mono">${row.tier1_total_monthly_usd.toFixed(2)}</td>
                    <td className="mono">${row.tier2_total_monthly_usd.toFixed(2)}</td>
                    <td className="mono">${row.tier1_cost_per_image_usd.toFixed(5)}</td>
                    <td>{row.direct_roi_multiple.toFixed(1)}&times;</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
