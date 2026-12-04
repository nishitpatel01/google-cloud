import { CheckCircle2, Clock, XCircle } from "lucide-react";
import type { StageEvent } from "../types/warroom";
import { formatDurationMs } from "../utils/format";

interface StageRailProps {
  stages: StageEvent[];
}

export function StageRail({ stages }: StageRailProps) {
  // Collapse started + completed pairs into latest state per stage_id preserving arrival order
  const orderedIds: string[] = [];
  const latestById = new Map<string, StageEvent>();
  for (const ev of stages) {
    if (!latestById.has(ev.stage_id)) orderedIds.push(ev.stage_id);
    latestById.set(ev.stage_id, ev);
  }

  if (orderedIds.length === 0) {
    return null;
  }

  return (
    <div className="stage-list">
      {orderedIds.map((id) => {
        const ev = latestById.get(id)!;
        return (
          <div key={id} className="stage-row">
            <div className="stage-row-head">
              <span className="stage-title">
                {ev.status === "completed" && <CheckCircle2 size={14} aria-hidden="true" />}
                {ev.status === "started" && <Clock size={14} aria-hidden="true" />}
                {ev.status === "failed" && <XCircle size={14} aria-hidden="true" />}
                {ev.label}
              </span>
              <span className="mono">{formatDurationMs(ev.duration_ms)}</span>
            </div>
            <div className="stage-sub">
              {ev.service}
              {ev.records_count !== null && ev.records_count !== undefined
                ? ` · ${ev.records_count} records`
                : ""}
              {ev.detail ? ` — ${ev.detail}` : ""}
            </div>
            {ev.sql_or_tool && (
              <details className="details-toggle">
                <summary>Technical detail · View SQL / MCP payload</summary>
                <pre className="code-block">{ev.sql_or_tool}</pre>
              </details>
            )}
          </div>
        );
      })}
    </div>
  );
}
