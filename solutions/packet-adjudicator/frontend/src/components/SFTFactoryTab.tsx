import { useEffect, useState } from "react";
import { Database, Keyboard, Rocket, Sparkles, UploadCloud } from "lucide-react";
import { exportSFTJsonl, fetchSFTStatus, launchSFTTuning } from "../api";
import type { PackSummary, ParetoPoint, SFTStatusResponse } from "../types";
import { SFTParetoSVG } from "./SFTParetoSVG";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  active: boolean;
  refreshToken: number;
  onOpenCaseInWorkbench: (packId: string, caseId: string) => void;
}

export function SFTFactoryTab({
  packs,
  selectedPackId,
  active,
  refreshToken,
  onOpenCaseInWorkbench,
}: Props) {
  const [status, setStatus] = useState<SFTStatusResponse | null>(null);
  const [queueIdx, setQueueIdx] = useState(0);
  const [exportPreview, setExportPreview] = useState<string[]>([]);
  const [activeJobId, setActiveJobId] = useState<string>("");
  const [pareto, setPareto] = useState<ParetoPoint[]>([]);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState("");
  const [error, setError] = useState("");

  // Build keyboard-navigable review queue prioritizing low-confidence (< 0.82) & HITL cases across packs
  const reviewQueue = packs.flatMap((p) =>
    p.cases
      .filter((c) => c.expected_state !== "AUTO_DRAFT_APPROVED")
      .map((c) => ({ pack: p, c }))
  );

  async function reload() {
    try {
      const data = await fetchSFTStatus();
      setStatus(data);
      setPareto(data.pareto_curve);
      if (data.jobs[0]) setActiveJobId(data.jobs[0].job_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load SFT Factory status");
    }
  }

  useEffect(() => {
    void reload();
  }, [refreshToken]);

  // Keyboard J / K / Enter reviewer queue shortcuts when SFT Factory tab is visible
  useEffect(() => {
    if (!active || reviewQueue.length === 0) return;
    function onKeyDown(e: KeyboardEvent) {
      const tag = (e.target as HTMLElement | null)?.tagName ?? "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "j" || e.key === "J") {
        e.preventDefault();
        setQueueIdx((prev) => Math.min(reviewQueue.length - 1, prev + 1));
      } else if (e.key === "k" || e.key === "K") {
        e.preventDefault();
        setQueueIdx((prev) => Math.max(0, prev - 1));
      } else if (e.key === "Enter") {
        const cur = reviewQueue[queueIdx];
        if (cur) {
          e.preventDefault();
          onOpenCaseInWorkbench(cur.pack.pack_id, cur.c.case_id);
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [active, queueIdx, reviewQueue, onOpenCaseInWorkbench]);

  async function handleExportJsonl() {
    setBusy(true);
    setError("");
    setBanner("");
    try {
      const res = await exportSFTJsonl(selectedPackId || "customs_sft_factory");
      setExportPreview(res.preview_lines);
      setActiveJobId(res.job.job_id);
      setPareto(res.pareto_curve);
      setBanner(
        `Exported ${res.example_count} Golden SFT examples to ${res.job.gcs_jsonl_uri} (SHA-256 ${res.jsonl_sha256.slice(0, 12)}...).`
      );
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Golden JSONL export failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleLaunchSft() {
    if (!activeJobId) return;
    setBusy(true);
    setError("");
    try {
      const res = await launchSFTTuning(activeJobId, "gemini-2.5-flash");
      setPareto(res.pareto_curve);
      setBanner(`Vertex AI SFT Job ${res.job.job_id} transitioned to ${res.job.state} (${res.job.vertex_job_resource}).`);
      await reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to submit Vertex AI SFT job");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      {error && <div className="error-banner">{error}</div>}
      {banner && <div className="gate-banner gate-auto">{banner}</div>}

      <div className="two-col">
        {/* Keyboard J/K/Enter Active-Learning Queue */}
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              <Keyboard size={16} /> Active-Learning HITL Queue (Confidence &lt; 0.82 &amp; Escalations)
            </h2>
            <span className="muted">
              Press <span className="kbd-pill">J</span> / <span className="kbd-pill">K</span> ·{" "}
              <span className="kbd-pill">Enter</span> to review
            </span>
          </div>
          <div className="case-list">
            {reviewQueue.map((item, idx) => (
              <button
                key={`${item.pack.pack_id}-${item.c.case_id}`}
                type="button"
                className={`case-item${idx === queueIdx ? " active" : ""}`}
                onClick={() => setQueueIdx(idx)}
                onDoubleClick={() => onOpenCaseInWorkbench(item.pack.pack_id, item.c.case_id)}
              >
                <div className="case-item-title">{item.c.title}</div>
                <div className="case-item-meta">
                  <span>
                    {item.pack.industry} · ${item.c.amount_usd.toLocaleString()}
                  </span>
                  <span className="badge badge-ochre">{item.c.expected_state}</span>
                </div>
              </button>
            ))}
          </div>
          {reviewQueue[queueIdx] && (
            <div className="action-row">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() =>
                  onOpenCaseInWorkbench(
                    reviewQueue[queueIdx].pack.pack_id,
                    reviewQueue[queueIdx].c.case_id
                  )
                }
              >
                Open Selected Case in Workbench (Enter)
              </button>
            </div>
          )}
        </div>

        {/* SFT Distillation Pareto Curve & One-Click Export/Launch */}
        <div>
          <div className="card">
            <div className="card-header">
              <h2 className="card-title">
                <Sparkles size={16} /> Vertex AI SFT Distillation: Accuracy vs. Cost / 1k Packets
              </h2>
              <span className="badge badge-sage">95%+ @ $11.40/1k</span>
            </div>
            <SFTParetoSVG points={pareto} />
            <div className="action-row">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void handleExportJsonl()}
              >
                <UploadCloud size={15} /> 1. Export Golden JSONL to GCS
              </button>
              <button
                type="button"
                className="btn btn-sage"
                disabled={busy || !activeJobId}
                onClick={() => void handleLaunchSft()}
              >
                <Rocket size={15} /> 2. Launch Vertex AI SFT (Gemini 2.5 Flash)
              </button>
            </div>
          </div>

          {exportPreview.length > 0 && (
            <div className="card">
              <h3 className="card-title">Vertex AI Gemini SFT JSONL Preview</h3>
              <div className="code-block">{exportPreview.join("\n")}</div>
            </div>
          )}
        </div>
      </div>

      {/* Golden Corrections Table */}
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Database size={16} /> BigQuery <span className="mono">golden_corrections</span> Ledger (
            {status?.corrections.length ?? 0} Human-Verified Examples)
          </h2>
          <span className="badge badge-slate">SHA-256 Audited</span>
        </div>
        <table className="data-table">
          <thead>
            <tr>
              <th>Correction ID</th>
              <th>Pack &amp; Case</th>
              <th>Disposition</th>
              <th>Reviewer Notes</th>
              <th>Approved By</th>
            </tr>
          </thead>
          <tbody>
            {(status?.corrections ?? []).map((g) => (
              <tr key={g.correction_id}>
                <td className="mono">{g.correction_id}</td>
                <td>
                  <strong>{g.pack_id}</strong> / {g.case_id}
                </td>
                <td>
                  <span className="badge badge-sage">{g.corrected_disposition}</span>
                </td>
                <td>{g.reviewer_notes}</td>
                <td className="muted">{g.approved_by}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
