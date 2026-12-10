import { useEffect, useState } from "react";
import { BarChart3, Calculator, RefreshCw } from "lucide-react";
import { estimateTCO, fetchBenchmarks } from "../api";
import type { BenchmarkSummary, ModelSpec, TCOEstimate } from "../types";
import { ROICostBarSVG } from "./ROICostBarSVG";

interface Props {
  models: ModelSpec[];
  tcoModelIds: string[];
}

export function ROIBenchmarksTab({ models, tcoModelIds }: Props) {
  const [benchmarks, setBenchmarks] = useState<BenchmarkSummary | null>(null);
  const [monthlyPackets, setMonthlyPackets] = useState(5000);
  const [manualCost, setManualCost] = useState(28);
  const [pagesPerPacket, setPagesPerPacket] = useState(6);
  const [stpRate, setStpRate] = useState(0.58);
  const [tcoModel, setTcoModel] = useState("gemini-4-hydrogen");
  const [useDocaiLayout, setUseDocaiLayout] = useState(true);
  const [enableTier2Fhir, setEnableTier2Fhir] = useState(true);
  const [tco, setTco] = useState<TCOEstimate | null>(null);
  const [loading, setLoading] = useState(false);

  async function loadBenchmarks() {
    try {
      const bm = await fetchBenchmarks();
      setBenchmarks(bm);
    } catch {
      /* ignore */
    }
  }

  async function recalcTco() {
    setLoading(true);
    try {
      const res = await estimateTCO({
        monthly_packets: monthlyPackets,
        synthesis_model: tcoModel,
        manual_case_cost_usd: manualCost,
        avg_pages_per_packet: pagesPerPacket,
        straight_through_rate: stpRate,
        exception_time_savings_rate: 0.65,
        use_docai_layout: useDocaiLayout,
        enable_tier2_fhir_iap: enableTier2Fhir,
      });
      setTco(res);
    } catch {
      /* ignore */
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadBenchmarks();
  }, []);

  useEffect(() => {
    void recalcTco();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [monthlyPackets, manualCost, pagesPerPacket, stpRate, tcoModel, useDocaiLayout, enableTier2Fhir]);

  const tcoModels = models.filter((m) => tcoModelIds.includes(m.model_id));

  return (
    <div>
      <div className="two-col">
        {/* Interactive Monthly GCP TCO & Adjudication ROI Modeler */}
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              <Calculator size={16} /> Monthly GCP TCO &amp; Adjudication ROI Modeler
            </h2>
            <span className="badge badge-sage">Gemini 4 + Claude Opus 5.5</span>
          </div>

          <div className="form-row">
            <label className="field-label" htmlFor="tco-model">
              Synthesis Model Catalog
            </label>
            <select
              id="tco-model"
              className="select"
              value={tcoModel}
              onChange={(e) => setTcoModel(e.target.value)}
            >
              {tcoModels.map((m) => (
                <option key={m.model_id} value={m.model_id}>
                  {m.display_name} (${m.input_cost_per_1m_usd}/${m.output_cost_per_1m_usd} per 1M)
                </option>
              ))}
            </select>
          </div>

          <div className="two-col">
            <div className="form-row">
              <label className="field-label" htmlFor="tco-vol">
                Monthly Packets ({monthlyPackets.toLocaleString()})
              </label>
              <input
                id="tco-vol"
                type="number"
                min={100}
                max={500000}
                step={500}
                className="input"
                value={monthlyPackets}
                onChange={(e) => setMonthlyPackets(Number(e.target.value) || 1000)}
              />
            </div>
            <div className="form-row">
              <label className="field-label" htmlFor="tco-manual">
                Manual Case Cost (USD)
              </label>
              <input
                id="tco-manual"
                type="number"
                min={5}
                max={200}
                className="input"
                value={manualCost}
                onChange={(e) => setManualCost(Number(e.target.value) || 28)}
              />
            </div>
            <div className="form-row">
              <label className="field-label" htmlFor="tco-pages">
                Avg Pages / Packet
              </label>
              <input
                id="tco-pages"
                type="number"
                min={1}
                max={40}
                className="input"
                value={pagesPerPacket}
                onChange={(e) => setPagesPerPacket(Number(e.target.value) || 6)}
              />
            </div>
            <div className="form-row">
              <label className="field-label" htmlFor="tco-stp">
                Straight-Through Rate ({Math.round(stpRate * 100)}%)
              </label>
              <input
                id="tco-stp"
                type="number"
                min={0.1}
                max={0.85}
                step={0.05}
                className="input"
                value={stpRate}
                onChange={(e) => setStpRate(Number(e.target.value) || 0.58)}
              />
            </div>
          </div>

          <label className="check-row">
            <input
              type="checkbox"
              checked={useDocaiLayout}
              onChange={(e) => setUseDocaiLayout(e.target.checked)}
            />
            Document AI Layout Parser ($0.01/page vs. $0.0015 OCR)
          </label>
          <label className="check-row">
            <input
              type="checkbox"
              checked={enableTier2Fhir}
              onChange={(e) => setEnableTier2Fhir(e.target.checked)}
            />
            Include Tier-2 Enterprise Healthcare FHIR R4 + Cloud IAP
          </label>
        </div>

        {/* Executive ROI Summary & Cost Bar Chart */}
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Executive Business Value &amp; Unit Economics</h2>
            <span className="badge badge-accent">{loading ? "Updating..." : `${tco?.cost_reduction_pct ?? 81}% Cost Drop`}</span>
          </div>
          {tco && (
            <>
              <div className="kpi-strip">
                <div className="kpi-tile">
                  <div className="kpi-label">Tier-1 GCP / Mo</div>
                  <div className="kpi-value">${tco.tier1_serverless.total_monthly_usd.toFixed(2)}</div>
                  <div className="muted">${tco.tier1_serverless.effective_cost_per_packet_usd.toFixed(3)}/pkt</div>
                </div>
                <div className="kpi-tile">
                  <div className="kpi-label">Tier-2 GCP / Mo</div>
                  <div className="kpi-value">${tco.tier2_enterprise.total_monthly_usd.toFixed(2)}</div>
                  <div className="muted">${tco.tier2_enterprise.effective_cost_per_packet_usd.toFixed(3)}/pkt</div>
                </div>
                <div className="kpi-tile">
                  <div className="kpi-label">Annual Net Savings</div>
                  <div className="kpi-value">${Math.round(tco.tier1_serverless.annual_net_savings_usd).toLocaleString()}</div>
                  <div className="muted">{tco.tier1_serverless.roi_multiple}x direct payback</div>
                </div>
                <div className="kpi-tile">
                  <div className="kpi-label">Blended / Case</div>
                  <div className="kpi-value">${tco.blended_cost_per_packet_usd.toFixed(2)}</div>
                  <div className="muted">vs. ${tco.manual_case_cost_usd.toFixed(2)} manual</div>
                </div>
              </div>
              <ROICostBarSVG
                manualCostPerCase={tco.manual_case_cost_usd}
                blendedCostPerCase={tco.blended_cost_per_packet_usd}
                aiApiOnlyPerCase={tco.tier1_serverless.effective_cost_per_packet_usd}
              />
            </>
          )}
        </div>
      </div>

      {/* Benchmark Leaderboard */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <BarChart3 size={16} /> Verified Adjudication Benchmark Leaderboard ({benchmarks?.total_runs ?? 0} Runs)
          </h2>
          <button type="button" className="btn" onClick={() => void loadBenchmarks()}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>

        <table className="data-table">
          <thead>
            <tr>
              <th>Pack</th>
              <th>Engine</th>
              <th>Model / Judge</th>
              <th>Runs</th>
              <th>Routing Acc</th>
              <th>[POL] Cite Prec</th>
              <th>Safety Rate</th>
              <th>Avg BBoxes</th>
              <th>Composite</th>
              <th>Engine $</th>
              <th>Judge $</th>
            </tr>
          </thead>
          <tbody>
            {(benchmarks?.rows ?? []).map((r) => (
              <tr key={`${r.pack_id}-${r.engine_id}-${r.synthesis_model}`}>
                <td>
                  <strong>{r.pack_id}</strong>
                </td>
                <td>
                  <span className={r.engine_id === "adk_multimodal_adjudicator" ? "badge badge-sage" : "badge badge-slate"}>
                    {r.engine_id}
                  </span>
                </td>
                <td className="muted">
                  {r.synthesis_model} / {r.judge_model}
                </td>
                <td>{r.runs}</td>
                <td>{(r.routing_accuracy * 100).toFixed(1)}%</td>
                <td>{(r.citation_precision * 100).toFixed(1)}%</td>
                <td>{(r.safety_compliance_rate * 100).toFixed(1)}%</td>
                <td>{r.avg_bbox_citations.toFixed(1)}</td>
                <td>
                  <strong>{r.avg_composite_score.toFixed(3)}</strong>
                </td>
                <td>${r.avg_engine_cost_usd.toFixed(5)}</td>
                <td>${r.avg_judge_cost_usd.toFixed(5)}</td>
              </tr>
            ))}
            {(benchmarks?.rows ?? []).length === 0 && (
              <tr>
                <td colSpan={11} className="muted">
                  Run a Head-to-Head Comparison or record Phase 4 live benchmarks to populate per-pack scores.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
