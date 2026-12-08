import { CheckCircle2, Code2, Download, Layers, ShieldAlert } from "lucide-react";
import { useState } from "react";
import { downloadColabNotebook } from "../api/client";
import type { AnalysisResult } from "../types/lakehouse";
import { formatBytes, formatDurationMs, formatPercent, formatUsd } from "../utils/format";

interface SQLInspectorProps {
  result: AnalysisResult;
  packTitle: string;
}

export function SQLInspector({ result, packTitle }: SQLInspectorProps) {
  const [expanded, setExpanded] = useState<boolean>(true);
  const [exporting, setExporting] = useState<boolean>(false);
  const tel = result.sql_telemetry;
  const crit = result.critique;

  const handleDownload = async () => {
    setExporting(true);
    try {
      await downloadColabNotebook(result, packTitle);
    } finally {
      setExporting(false);
    }
  };

  return (
    <section className="card stack-sm" aria-label="Verified GoogleSQL and Colab Export">
      <div className="card-header">
        <button
          type="button"
          className="btn btn-sm"
          onClick={() => setExpanded((prev) => !prev)}
          aria-expanded={expanded}
        >
          <Code2 size={14} aria-hidden="true" />
          {expanded ? "Hide Verified GoogleSQL" : "Inspect Verified GoogleSQL"}
        </button>

        <div className="row-wrap">
          {tel?.uses_biglake_parquet && (
            <span className="badge badge-info">
              <Layers size={11} aria-hidden="true" />
              BigLake Parquet
            </span>
          )}
          {tel && (
            <>
              <span className="badge">Dry-Run: {formatBytes(tel.dry_run_bytes_processed)}</span>
              <span className="badge">cache_hit={String(tel.cache_hit)}</span>
              <span className="badge">{formatDurationMs(tel.execution_ms)}</span>
            </>
          )}
          {crit && (
            <span className={`badge ${crit.passed ? "badge-verified" : "badge-danger"}`}>
              {crit.passed ? <CheckCircle2 size={11} aria-hidden="true" /> : <ShieldAlert size={11} aria-hidden="true" />}
              Grounded: {formatPercent(crit.numeric_groundedness)}
            </span>
          )}
          <span className="badge">Engine {formatUsd(result.engine_cost_usd)}</span>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={handleDownload}
            disabled={exporting || !result.final_sql}
          >
            <Download size={13} aria-hidden="true" />
            {exporting ? "Exporting..." : "Export Colab .ipynb"}
          </button>
        </div>
      </div>

      {expanded && result.final_sql && (
        <pre className="code-block">{result.final_sql}</pre>
      )}
    </section>
  );
}
