import { useCallback, useEffect, useState } from "react";
import { Activity, RefreshCw } from "lucide-react";
import { fetchSpcSummary } from "../api";
import type { DemoMode, PackSummary, SPCSummaryResponse } from "../types";
import { DefectParetoSVG } from "./DefectParetoSVG";
import { SPCControlChartSVG } from "./SPCControlChartSVG";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
  mode: DemoMode;
}

export function SPCParetoTab({ packs, selectedPackId, onSelectPack, mode }: Props) {
  const [data, setData] = useState<SPCSummaryResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string>("");

  const load = useCallback(async () => {
    if (!selectedPackId) return;
    setLoading(true);
    setError("");
    try {
      const res = await fetchSpcSummary(selectedPackId, mode);
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [selectedPackId, mode]);

  useEffect(() => {
    void load();
  }, [load]);

  const anomalies = (data?.series ?? []).filter((p) => p.is_anomaly).reverse();

  return (
    <div className="stack-md">
      <div className="card card-compact row-between">
        <div className="row-wrap">
          <h2 className="card-title">
            <Activity size={16} /> Statistical Process Control (SPC) &amp; Defect Pareto
          </h2>
          {data && (
            <span className={`pill mono ${data.source === "bqml_arima_plus" ? "pill-sage" : "pill-slate"}`}>
              {data.source} · {data.model_name}
            </span>
          )}
        </div>
        <div className="row-wrap">
          <select
            className="select select-auto"
            aria-label="SPC Pack"
            value={selectedPackId}
            onChange={(e) => onSelectPack(e.target.value)}
          >
            {packs.map((p) => (
              <option key={p.pack_id} value={p.pack_id}>
                {p.title}
              </option>
            ))}
          </select>
          <button type="button" className="btn" disabled={loading} onClick={load}>
            <RefreshCw size={14} /> {loading ? "Loading…" : "Refresh"}
          </button>
        </div>
      </div>

      {error && <div className="notice-box notice-error">{error}</div>}

      {data && (
        <>
          <div className="kpi-grid">
            <div className="kpi-tile">
              <div className="kpi-label">Units Inspected (60d)</div>
              <div className="kpi-value">{data.total_inspected.toLocaleString()}</div>
              <div className="kpi-sub">{data.series.length} daily shift summaries</div>
            </div>
            <div className="kpi-tile">
              <div className="kpi-label">Total Defects</div>
              <div className="kpi-value">{data.total_defects.toLocaleString()}</div>
              <div className="kpi-sub">Avg rate {(data.avg_defect_rate * 100).toFixed(2)}%</div>
            </div>
            <div className="kpi-tile">
              <div className="kpi-label">Latest Shift Rate</div>
              <div className="kpi-value">{(data.latest_defect_rate * 100).toFixed(2)}%</div>
              <div className="kpi-sub">
                {data.latest_defect_rate > data.avg_defect_rate * 2 ? "Elevated above UCL" : "Within control band"}
              </div>
            </div>
            <div className="kpi-tile">
              <div className="kpi-label">Anomalies Flagged</div>
              <div className="kpi-value">{data.anomaly_count}</div>
              <div className="kpi-sub">p &ge; 0.95 threshold</div>
            </div>
          </div>

          <div className="two-col-grid">
            <section className="card stack-sm">
              <div className="row-between">
                <h3 className="card-title">Defect Rate Control Chart (UCL / LCL)</h3>
                <span className="muted">Shaded 95% confidence band · Red = anomaly</span>
              </div>
              <SPCControlChartSVG series={data.series} />
            </section>

            <section className="card stack-sm">
              <div className="row-between">
                <h3 className="card-title">Defect Pareto &amp; Cumulative Share</h3>
                <span className="muted">Red = CRITICAL · Ochre = MINOR · Line = cum %</span>
              </div>
              <DefectParetoSVG items={data.pareto} />
            </section>
          </div>

          <section className="card stack-sm">
            <h3 className="card-title">Detected SPC Anomalies &amp; Top Defects</h3>
            {anomalies.length === 0 ? (
              <div className="muted">No shifts exceeded control limits.</div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Shift</th>
                      <th>Inspected</th>
                      <th>Defects</th>
                      <th>Defect Rate</th>
                      <th>Upper Control Limit</th>
                      <th>Anomaly Prob</th>
                    </tr>
                  </thead>
                  <tbody>
                    {anomalies.map((a) => (
                      <tr key={a.shift_ts}>
                        <td className="mono">{a.shift_label}</td>
                        <td>{a.inspected_count}</td>
                        <td>{a.defect_count}</td>
                        <td>
                          <span className="pill pill-crimson">{(a.defect_rate * 100).toFixed(2)}%</span>
                        </td>
                        <td className="mono">{(a.upper_bound * 100).toFixed(2)}%</td>
                        <td className="mono">{(a.anomaly_probability * 100).toFixed(2)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
