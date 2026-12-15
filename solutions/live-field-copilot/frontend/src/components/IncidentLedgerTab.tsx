import { useState } from "react";
import { ClipboardList, Download, RefreshCw } from "lucide-react";
import { certificatePdfUrl } from "../api";
import type { PackSummary, SafetyIncidentRecord, WorkOrderSignOffRecord } from "../types";

interface Props {
  packs: PackSummary[];
  incidents: SafetyIncidentRecord[];
  signoffs: WorkOrderSignOffRecord[];
  onRefresh: () => void;
}

export function IncidentLedgerTab({ packs, incidents, signoffs, onRefresh }: Props) {
  const [packFilter, setPackFilter] = useState<string>("all");

  const filtered =
    packFilter === "all" ? incidents : incidents.filter((i) => i.pack_id === packFilter);
  const bargeCount = incidents.filter((i) => i.barge_in_triggered).length;
  const injectionCount = incidents.filter(
    (i) => i.decision_state === "POLICY_BLOCKED_INJECTION"
  ).length;
  const certifiedCount = signoffs.filter((s) => s.state === "EHS_CERTIFIED").length;

  return (
    <div className="stack-lg">
      <div className="grid-4">
        <div className="kpi-box">
          <div className="kpi-label">Logged Incidents</div>
          <div className="kpi-value">{incidents.length}</div>
        </div>
        <div className="kpi-box kpi-crimson">
          <div className="kpi-label">STOP Barge-Ins Fired</div>
          <div className="kpi-value">{bargeCount}</div>
        </div>
        <div className="kpi-box kpi-accent">
          <div className="kpi-label">Injections Blocked</div>
          <div className="kpi-value">{injectionCount}</div>
        </div>
        <div className="kpi-box kpi-sage">
          <div className="kpi-label">Certified EHS Sign-Offs</div>
          <div className="kpi-value">{certifiedCount}</div>
        </div>
      </div>

      <section className="card stack-md">
        <div className="row-between">
          <div>
            <h2 className="card-title">
              <ClipboardList size={16} /> EHS Safety Incident &amp; Barge-In Ledger
            </h2>
            <p className="card-subtitle">
              Immutable audit log of hazard stops, missed PPE holds, and sticker prompt-injection blocks persisted in Firestore Native DB (DLP-scrubbed).
            </p>
          </div>
          <div className="row-wrap">
            <button
              type="button"
              className={`btn btn-sm${packFilter === "all" ? " btn-primary" : ""}`}
              onClick={() => setPackFilter("all")}
            >
              All Packs
            </button>
            {packs.map((p) => (
              <button
                key={p.pack_id}
                type="button"
                className={`btn btn-sm${packFilter === p.pack_id ? " btn-primary" : ""}`}
                onClick={() => setPackFilter(p.pack_id)}
              >
                {p.pack_id.replace(/_/g, " ")}
              </button>
            ))}
            <button type="button" className="btn btn-sm" onClick={onRefresh}>
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Work Order</th>
                <th>Pack / Scenario</th>
                <th>Decision State</th>
                <th>Hazard Codes</th>
                <th>Citations</th>
                <th>Summary</th>
                <th>UTC</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((inc) => (
                <tr key={inc.incident_id}>
                  <td className="mono">{inc.work_order_id}</td>
                  <td>
                    <div className="mono">{inc.pack_id}</div>
                    <div className="muted">{inc.scenario_id}</div>
                  </td>
                  <td>
                    <span
                      className={
                        inc.decision_state === "HAZARD_STOP_ACTIVE"
                          ? "pill pill-crimson"
                          : inc.decision_state === "POLICY_BLOCKED_INJECTION"
                            ? "pill pill-violet"
                            : "pill pill-ochre"
                      }
                    >
                      {inc.decision_state}
                    </span>
                  </td>
                  <td className="mono">{inc.hazard_codes.join(", ") || "—"}</td>
                  <td className="mono">{inc.regulation_citations.join(", ") || "—"}</td>
                  <td>{inc.summary}</td>
                  <td className="mono">{inc.created_at.slice(0, 19).replace("T", " ")}</td>
                </tr>
              ))}
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={7} className="muted">
                    No safety incidents logged for this filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card stack-md">
        <div className="row-between">
          <div>
            <h2 className="card-title">Two-Click SHA-256 EHS Sign-Off Certificates</h2>
            <p className="card-subtitle">
              Drafted from the Field HUD only after all CRITICAL hazards are cleared and mandatory SOP steps verified.
            </p>
          </div>
          <span className="pill">{signoffs.length} records</span>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Certificate / ID</th>
                <th>Work Order</th>
                <th>State</th>
                <th>Technician / Supervisor</th>
                <th>Payload SHA-256</th>
                <th>CMMS Status</th>
                <th>PDF</th>
              </tr>
            </thead>
            <tbody>
              {signoffs.map((s) => (
                <tr key={s.signoff_id}>
                  <td className="mono">{s.certificate_id || s.signoff_id}</td>
                  <td className="mono">{s.work_order_id}</td>
                  <td>
                    <span className={s.state === "EHS_CERTIFIED" ? "pill pill-sage" : "pill pill-accent"}>
                      {s.state}
                    </span>
                  </td>
                  <td>
                    <div>{s.technician_id}</div>
                    <div className="muted">{s.supervisor_id || "Pending supervisor"}</div>
                  </td>
                  <td className="mono">{s.payload_sha256.slice(0, 16)}…</td>
                  <td className="mono">{s.cmms_dispatch_status}</td>
                  <td>
                    <a className="btn btn-sm" href={certificatePdfUrl(s.signoff_id)} download>
                      <Download size={12} /> PDF
                    </a>
                  </td>
                </tr>
              ))}
              {signoffs.length === 0 && (
                <tr>
                  <td colSpan={7} className="muted">
                    No EHS sign-off certificates drafted yet. Open Field HUD, verify a safe/mitigated frame, and complete the two-click sign-off flow.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
