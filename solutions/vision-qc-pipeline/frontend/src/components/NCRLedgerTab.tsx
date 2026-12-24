import { useState } from "react";
import { ClipboardList, FileDown, RefreshCw } from "lucide-react";
import { dispositionBadgeClass, ncrPdfUrl } from "../api";
import type { CAPARecord, PackSummary, QCRunSummary } from "../types";

interface Props {
  packs: PackSummary[];
  runs: QCRunSummary[];
  records: CAPARecord[];
  onRefresh: () => void;
}

export function NCRLedgerTab({ packs, runs, records, onRefresh }: Props) {
  const [packFilter, setPackFilter] = useState<string>("");

  const filteredRecords = packFilter ? records.filter((r) => r.pack_id === packFilter) : records;
  const filteredRuns = packFilter ? runs.filter((r) => r.pack_id === packFilter) : runs;

  return (
    <div className="stack-md">
      <section className="card card-compact row-between">
        <h2 className="card-title">
          <ClipboardList size={16} /> NCR / CAPA Ledger &amp; Inspection Run Audit
        </h2>
        <div className="row-wrap">
          <select
            className="select select-auto"
            aria-label="Filter Ledger by Pack"
            value={packFilter}
            onChange={(e) => setPackFilter(e.target.value)}
          >
            <option value="">All Packs</option>
            {packs.map((p) => (
              <option key={p.pack_id} value={p.pack_id}>
                {p.title}
              </option>
            ))}
          </select>
          <button type="button" className="btn" onClick={onRefresh}>
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
      </section>

      <section className="card stack-sm">
        <div className="row-between">
          <h3 className="card-title">Two-Click SHA-256 NCR / CAPA Tickets</h3>
          <span className="pill">{filteredRecords.length}</span>
        </div>
        {filteredRecords.length === 0 ? (
          <div className="muted">
            No NCR/CAPA tickets drafted yet. Draft, approve, and dispatch a ticket from the QC Workbench.
          </div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Ticket</th>
                  <th>State</th>
                  <th>Original</th>
                  <th>Action</th>
                  <th>Lot</th>
                  <th>Approver</th>
                  <th>SHA-256</th>
                  <th>PDF</th>
                </tr>
              </thead>
              <tbody>
                {filteredRecords.map((rec) => (
                  <tr key={rec.capa_id}>
                    <td className="mono">{rec.ticket_number}</td>
                    <td>
                      <span className="pill pill-accent mono">{rec.state}</span>
                    </td>
                    <td>
                      <span className={dispositionBadgeClass(rec.original_state)}>{rec.original_state}</span>
                    </td>
                    <td className="mono">{rec.action}</td>
                    <td className="mono">{rec.lot_id}</td>
                    <td>{rec.approver_id || "—"}</td>
                    <td className="mono">{rec.payload_sha256.slice(0, 12)}…</td>
                    <td>
                      <a
                        className="btn btn-sm"
                        href={ncrPdfUrl(rec.capa_id)}
                        download={`ncr-${rec.capa_id}.pdf`}
                      >
                        <FileDown size={13} /> PDF
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card stack-sm">
        <div className="row-between">
          <h3 className="card-title">Recent Inspection Runs</h3>
          <span className="pill">{filteredRuns.length}</span>
        </div>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Run ID</th>
                <th>Pack / Scenario</th>
                <th>Lot</th>
                <th>Disposition</th>
                <th>Defects</th>
                <th>Cite Prec</th>
                <th>Summary</th>
              </tr>
            </thead>
            <tbody>
              {filteredRuns.map((r) => (
                <tr key={r.run_id}>
                  <td className="mono">{r.run_id}</td>
                  <td className="mono">
                    {r.pack_id} / {r.scenario_id}
                  </td>
                  <td className="mono">{r.lot_id}</td>
                  <td>
                    <span className={dispositionBadgeClass(r.decision_state)}>{r.decision_state}</span>
                  </td>
                  <td>
                    {r.critical_count}C / {r.minor_count}M
                  </td>
                  <td>{Math.round(r.citation_precision * 100)}%</td>
                  <td className="muted">{r.summary}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
