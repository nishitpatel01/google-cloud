import { FileSearch, ShieldAlert } from "lucide-react";
import type {
  IntelRecordPayload,
  RunbookPayload,
  TelemetryEventPayload,
} from "../types/warroom";

interface EvidenceInspectorProps {
  events: TelemetryEventPayload[];
  intel: IntelRecordPayload[];
  runbooks: RunbookPayload[];
  highlightedId: string | null;
}

export function EvidenceInspector({
  events,
  intel,
  runbooks,
  highlightedId,
}: EvidenceInspectorProps) {
  const matchedEvent = events.find((e) => e.event_id === highlightedId) ?? events[0] ?? null;
  const matchedIntel = intel.find((r) => r.intel_id === highlightedId) ?? null;
  const matchedRunbook = runbooks.find((rb) => rb.runbook_id === highlightedId) ?? null;

  return (
    <div className="card">
      <div className="card-header">
        <h3 className="card-title">
          <FileSearch size={15} aria-hidden="true" />
          Source Evidence &amp; Quarantined Telemetry Inspector
        </h3>
        {highlightedId && <span className="badge badge-info">Inspecting: {highlightedId}</span>}
      </div>

      {matchedIntel && (
        <div className="option-card option-card-selected">
          <div className="row-wrap">
            <strong>{matchedIntel.title}</strong>
            <span className="badge badge-verified">{matchedIntel.data_origin}</span>
            <span className="badge">{matchedIntel.license_name}</span>
          </div>
          <p className="page-subtitle">{matchedIntel.summary}</p>
          <div className="stage-sub">Source: {matchedIntel.source_name}</div>
        </div>
      )}

      {matchedRunbook && (
        <div className="option-card option-card-selected">
          <div className="row-wrap">
            <strong>{matchedRunbook.title}</strong>
            <span className="badge badge-verified">{matchedRunbook.category}</span>
          </div>
          <p className="page-subtitle">{matchedRunbook.content}</p>
          {matchedRunbook.safe_commands.length > 0 && (
            <pre className="code-block">{matchedRunbook.safe_commands.join("\n")}</pre>
          )}
        </div>
      )}

      {!matchedIntel && !matchedRunbook && matchedEvent && (
        <div className="stack-sm">
          <div className="row-wrap">
            <strong className="mono">{matchedEvent.event_id}</strong>
            <span className="badge">{matchedEvent.source_table}</span>
            <span className="badge">{matchedEvent.action}</span>
            {(matchedEvent.injection_detected || matchedEvent.contains_prompt_injection) && (
              <span className="badge badge-danger">
                <ShieldAlert size={12} aria-hidden="true" />
                Prompt Injection Quarantined
              </span>
            )}
          </div>
          <div className="stage-sub">
            Actor: <span className="mono">{matchedEvent.actor}</span> · Resource:{" "}
            <span className="mono">{matchedEvent.resource}</span> · Time: {matchedEvent.timestamp_iso}
          </div>
          <pre className="code-block">
            {matchedEvent.quarantined_message ?? matchedEvent.raw_message ?? ""}
          </pre>
        </div>
      )}

      {events.length > 0 && (
        <details className="details-toggle">
          <summary>View all {events.length} telemetry events &amp; {intel.length} correlated public intel records</summary>
          <div className="stack-sm">
            {events.map((ev) => (
              <div key={ev.event_id} className="stage-row">
                <div className="row-wrap">
                  <span className="mono">
                    <strong>{ev.event_id}</strong>
                  </span>
                  <span className="badge">{ev.source_table}</span>
                  <span className="badge">{ev.action}</span>
                  <span className="badge badge-modeled">{ev.data_origin}</span>
                </div>
                <div className="stage-sub">{ev.quarantined_message ?? ev.raw_message}</div>
              </div>
            ))}
            {intel.map((rec) => (
              <div key={rec.intel_id} className="stage-row">
                <div className="row-wrap">
                  <span className="mono">
                    <strong>{rec.intel_id}</strong>
                  </span>
                  <span className="badge badge-verified">{rec.data_origin}</span>
                  <span className="badge">{rec.source_name}</span>
                </div>
                <div className="stage-sub">{rec.title}</div>
              </div>
            ))}
          </div>
        </details>
      )}
    </div>
  );
}
