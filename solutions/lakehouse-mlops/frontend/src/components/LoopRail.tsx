import { AlertTriangle, CheckCircle2, Loader2, RefreshCw, XCircle } from "lucide-react";
import type { LoopStageEvent } from "../types/lakehouse";
import { formatBytes, formatDurationMs } from "../utils/format";

interface LoopRailProps {
  stages: LoopStageEvent[];
  running: boolean;
}

export function LoopRail({ stages, running }: LoopRailProps) {
  // Collapse started + terminal updates by stage_id so each step appears cleanly once
  const collapsed = new Map<string, LoopStageEvent>();
  for (const ev of stages) {
    collapsed.set(ev.stage_id, ev);
  }
  const ordered = Array.from(collapsed.values());

  if (ordered.length === 0 && !running) {
    return (
      <div className="banner banner-info">
        <span>
          Select a curated business question or type a custom analytics query to trace the bounded
          3-iteration ADK LoopAgent (SchemaCatalog → SQLAuthor → Dry-Run Byte Cap → StatisticalCritic).
        </span>
      </div>
    );
  }

  return (
    <div className="loop-rail" role="list" aria-label="LoopAgent self-correction stages">
      {ordered.map((st) => {
        const cls =
          st.status === "completed"
            ? "loop-step loop-step-completed"
            : st.status === "warning"
            ? "loop-step loop-step-warning"
            : st.status === "failed"
            ? "loop-step loop-step-failed"
            : "loop-step";
        return (
          <div key={st.stage_id} className={cls} role="listitem">
            <div className="row-between">
              <span className="loop-step-title">{st.label}</span>
              {st.status === "completed" && <CheckCircle2 size={14} aria-hidden="true" />}
              {st.status === "warning" && <AlertTriangle size={14} aria-hidden="true" />}
              {st.status === "failed" && <XCircle size={14} aria-hidden="true" />}
              {st.status === "started" && <Loader2 size={14} aria-hidden="true" />}
            </div>
            <div className="stage-sub">
              {st.service}
              {st.iteration ? ` · Iter ${st.iteration}/3` : ""}
              {st.duration_ms > 0 ? ` · ${formatDurationMs(st.duration_ms)}` : ""}
            </div>
            {st.detail && <div className="stage-sub">{st.detail}</div>}
            {(st.bytes_processed !== null || st.cache_hit !== null) && (
              <div className="row-wrap">
                {st.bytes_processed !== null && (
                  <span className="badge badge-info">{formatBytes(st.bytes_processed)}</span>
                )}
                {st.cache_hit !== null && (
                  <span className="badge">
                    <RefreshCw size={10} aria-hidden="true" />
                    cache_hit={String(st.cache_hit)}
                  </span>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
