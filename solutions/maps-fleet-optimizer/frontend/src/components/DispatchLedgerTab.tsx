import { useState } from "react";
import { ClipboardList, Download, RefreshCw } from "lucide-react";
import type { DispatchPublishRecord, DispatchRunSummary, PackSummary } from "../types";

interface Props {
  packs: PackSummary[];
  runs: DispatchRunSummary[];
  records: DispatchPublishRecord[];
  onRefresh: () => void;
}

export function DispatchLedgerTab({ packs, runs, records, onRefresh }: Props) {
  const [filterPack, setFilterPack] = useState<string>("");
  const visibleRuns = filterPack ? runs.filter((r) => r.pack_id === filterPack) : runs;
  const visibleRecords = filterPack ? records.filter((r) => r.pack_id === filterPack) : records;

  const badgeForState = (state: string) => {
    if (state === "DISPATCH_OPTIMIZED_FEASIBLE" || state === "DISPATCH_PUBLISHED") return "pill pill-sage";
    if (state === "FEASIBILITY_HOLD_CONFLICT") return "pill pill-crimson";
    if (state === "POLICY_BLOCKED_INJECTION") return "pill pill-violet";
    return "pill pill-ochre";
  };

  return (
    <div className="stack-md">
      <div className="card row-between">
        <h2 className="card-title">
          <ClipboardList size={16} /> Dispatch Audit Ledger &amp; Published Route Manifests
        </h2>
        <div className="row-wrap">
          <select
            className="select"
            aria-label="Filter ledger by industry pack"
            value={filterPack}
            onChange={(e) => setFilterPack(e.target.value)}
          >
            <option value="">All Industry Packs</option>
            {packs.map((p) => (
              <option key={p.pack_id} value={p.pack_id}>
                {p.title}
              </option>
            ))}
          </select>
          <button type="button" className="btn" onClick={onRefresh}>
            <RefreshCw size={13} /> Refresh
          </button>
        </div>
      </div>

      <div className="card">
        <h3 className="card-title">Two-Click Approved &amp; Published Manifests ({visibleRecords.length})</h3>
        {visibleRecords.length === 0 ? (
          <div className="muted">
            No dispatch manifests drafted yet. Optimize a feasible scenario in Dispatch Studio and run Draft → Approve → Publish.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Manifest ID</th>
                  <th>Pack / Scenario</th>
                  <th>State</th>
                  <th>Stops / Miles</th>
                  <th>Approver</th>
                  <th>SHA-256</th>
                  <th>Webhook</th>
                  <th>PDF</th>
                </tr>
              </thead>
              <tbody>
                {visibleRecords.map((rec) => (
                  <tr key={rec.publish_id}>
                    <td className="mono">{rec.manifest_id || rec.publish_id}</td>
                    <td>
                      {rec.pack_id} · <span className="mono">{rec.scenario_id}</span>
                    </td>
                    <td>
                      <span className={badgeForState(rec.state)}>{rec.state}</span>
                    </td>
                    <td className="mono">
                      {rec.total_stops_assigned} · {rec.total_miles.toFixed(2)} mi
                    </td>
                    <td>{rec.approver_id || "—"}</td>
                    <td className="mono">{rec.payload_sha256.slice(0, 12)}…</td>
                    <td className="muted">{rec.webhook_dispatch_status}</td>
                    <td>
                      <a
                        className="btn btn-sm"
                        href={`/api/v1/dispatch/${encodeURIComponent(rec.publish_id)}/manifest.pdf`}
                        download
                      >
                        <Download size={12} /> PDF
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card">
        <h3 className="card-title">Recorded Dispatch Optimization Runs ({visibleRuns.length})</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Run ID</th>
                <th>Pack / Scenario</th>
                <th>Decision State</th>
                <th>Miles (Saved)</th>
                <th>Violations</th>
                <th>Cite Prec</th>
                <th>Summary</th>
              </tr>
            </thead>
            <tbody>
              {visibleRuns.map((r) => (
                <tr key={r.run_id}>
                  <td className="mono">{r.run_id}</td>
                  <td>
                    {r.pack_id} · <span className="mono">{r.scenario_id}</span>
                  </td>
                  <td>
                    <span className={badgeForState(r.decision_state)}>{r.decision_state}</span>
                  </td>
                  <td className="mono">
                    {r.total_miles.toFixed(2)} ({r.miles_saved >= 0 ? "-" : "+"}
                    {Math.abs(r.miles_saved).toFixed(2)})
                  </td>
                  <td className="mono">{r.violation_count}</td>
                  <td className="mono">{(r.citation_precision * 100).toFixed(0)}%</td>
                  <td>{r.summary}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
