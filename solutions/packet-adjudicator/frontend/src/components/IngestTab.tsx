import { useEffect, useState } from "react";
import { FileUp, ShieldAlert, ShieldCheck, Trash2 } from "lucide-react";
import {
  deleteIngestedItem,
  fetchIngestedItems,
  uploadBYOPacket,
  uploadBYOPolicy,
} from "../api";
import type { PackSummary } from "../types";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  onPacksChanged: () => void;
  onOpenUploadedPacket: (packId: string, uploadId: string) => void;
}

export function IngestTab({
  packs,
  selectedPackId,
  onPacksChanged,
  onOpenUploadedPacket,
}: Props) {
  const [packId, setPackId] = useState(selectedPackId || packs[0]?.pack_id || "reg_e_disputes");
  const [policyTopic, setPolicyTopic] = useState("custom_policy");
  const [policyFile, setPolicyFile] = useState<File | null>(null);
  const [packetFile, setPacketFile] = useState<File | null>(null);
  const [packetAmount, setPacketAmount] = useState("750");
  const [claimant, setClaimant] = useState("BYO Customer Packet");
  const [preview, setPreview] = useState<Record<string, unknown> | null>(null);
  const [items, setItems] = useState<{
    policies: Array<Record<string, unknown>>;
    packets: Array<Record<string, unknown>>;
  }>({ policies: [], packets: [] });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function refreshItems() {
    try {
      const data = await fetchIngestedItems();
      setItems(data);
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    void refreshItems();
  }, []);

  async function handleUploadPolicy() {
    if (!policyFile) return;
    setBusy(true);
    setError("");
    try {
      const res = await uploadBYOPolicy(packId, policyTopic, policyFile);
      setPreview(res);
      setPolicyFile(null);
      await refreshItems();
      onPacksChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Policy upload failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleUploadPacket() {
    if (!packetFile) return;
    setBusy(true);
    setError("");
    try {
      const res = await uploadBYOPacket(packId, Number(packetAmount) || 0, claimant, packetFile);
      setPreview(res);
      setPacketFile(null);
      await refreshItems();
      onPacksChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "PDF packet upload failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(itemId: string) {
    try {
      await deleteIngestedItem(itemId);
      await refreshItems();
      onPacksChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delete failed");
    }
  }

  const dlpPreview = preview?.dlp_summary as { findings_count?: number; engine_used?: string } | undefined;
  const injPreview = preview?.injection_finding as { detected?: boolean; reasons?: string[] } | undefined;

  return (
    <div>
      {error && <div className="error-banner">{error}</div>}

      <div className="two-col">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              <FileUp size={16} /> Upload BYO Policy Document
            </h2>
            <span className="badge badge-sage">Cloud DLP + BQ Vector</span>
          </div>
          <div className="form-row">
            <label className="field-label" htmlFor="ing-pol-pack">
              Target Industry Pack
            </label>
            <select
              id="ing-pol-pack"
              className="select"
              value={packId}
              onChange={(e) => setPackId(e.target.value)}
            >
              {packs.map((p) => (
                <option key={p.pack_id} value={p.pack_id}>
                  {p.title}
                </option>
              ))}
            </select>
          </div>
          <div className="form-row">
            <label className="field-label" htmlFor="ing-pol-topic">
              Policy Topic Tag
            </label>
            <input
              id="ing-pol-topic"
              className="input"
              value={policyTopic}
              onChange={(e) => setPolicyTopic(e.target.value)}
            />
          </div>
          <div className="form-row">
            <label className="field-label" htmlFor="ing-pol-file">
              File (.md, .txt, .csv, .json, .pdf — max 10 MiB)
            </label>
            <input
              id="ing-pol-file"
              type="file"
              accept=".txt,.md,.csv,.json,.pdf"
              className="input"
              onChange={(e) => setPolicyFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !policyFile}
            onClick={() => void handleUploadPolicy()}
          >
            Scrub with Cloud DLP &amp; Ingest Policy
          </button>
        </div>

        <div className="card">
          <div className="card-header">
            <h2 className="card-title">
              <FileUp size={16} /> Upload BYO Claim / PA / Invoice PDF Packet
            </h2>
            <span className="badge badge-ochre">DocAI BBox + Injection Scan</span>
          </div>
          <div className="form-row">
            <label className="field-label" htmlFor="ing-pkt-claimant">
              Claimant / Entity Label
            </label>
            <input
              id="ing-pkt-claimant"
              className="input"
              value={claimant}
              onChange={(e) => setClaimant(e.target.value)}
            />
          </div>
          <div className="form-row">
            <label className="field-label" htmlFor="ing-pkt-amt">
              Claimed Amount (USD)
            </label>
            <input
              id="ing-pkt-amt"
              type="number"
              className="input"
              value={packetAmount}
              onChange={(e) => setPacketAmount(e.target.value)}
            />
          </div>
          <div className="form-row">
            <label className="field-label" htmlFor="ing-pkt-file">
              Packet PDF (.pdf — max 10 MiB)
            </label>
            <input
              id="ing-pkt-file"
              type="file"
              accept=".pdf"
              className="input"
              onChange={(e) => setPacketFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !packetFile}
            onClick={() => void handleUploadPacket()}
          >
            Extract BBoxes, Scan Hidden Layers &amp; Stage Packet
          </button>
        </div>
      </div>

      {preview && (
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">
              {injPreview?.detected ? <ShieldAlert size={16} /> : <ShieldCheck size={16} />}
              Live Security &amp; Cloud DLP Ingest Preview
            </h3>
            <div className="chip-row">
              <span className="badge badge-sage">
                DLP Masked: {dlpPreview?.findings_count ?? 0} ({dlpPreview?.engine_used ?? "dlp"})
              </span>
              <span className={injPreview?.detected ? "badge badge-crimson" : "badge badge-sage"}>
                {injPreview?.detected ? "HIDDEN INJECTION FLAGGED" : "CLEAN PDF LAYER"}
              </span>
            </div>
          </div>
          <div className="letter-box">{String(preview.preview_excerpt || "")}</div>
          {preview.kind === "packet" && Boolean(preview.upload_id) && (
            <div className="action-row">
              <button
                type="button"
                className="btn btn-sage"
                onClick={() =>
                  onOpenUploadedPacket(String(preview.pack_id), String(preview.upload_id))
                }
              >
                Adjudicate Uploaded Packet in Workbench
              </button>
            </div>
          )}
        </div>
      )}

      <div className="card">
        <h3 className="card-title">
          Active Customer BYO Items ({items.packets.length} Packets · {items.policies.length} Policy Chunks)
        </h3>
        <table className="data-table">
          <thead>
            <tr>
              <th>Type</th>
              <th>ID</th>
              <th>Pack</th>
              <th>Name</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {items.packets.map((pkt) => (
              <tr key={String(pkt.upload_id)}>
                <td>
                  <span className="badge badge-accent">Packet PDF</span>
                </td>
                <td className="mono">{String(pkt.upload_id)}</td>
                <td>{String(pkt.pack_id)}</td>
                <td>{String(pkt.filename)}</td>
                <td className="action-row">
                  <button
                    type="button"
                    className="btn"
                    onClick={() =>
                      onOpenUploadedPacket(String(pkt.pack_id), String(pkt.upload_id))
                    }
                  >
                    Open
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void handleDelete(String(pkt.upload_id))}
                  >
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            ))}
            {items.policies.map((pol) => (
              <tr key={String(pol.chunk_id)}>
                <td>
                  <span className="badge badge-sage">Policy Chunk</span>
                </td>
                <td className="mono">{String(pol.chunk_id)}</td>
                <td>{String(pol.pack_id)}</td>
                <td>{String(pol.section)}</td>
                <td>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => void handleDelete(String(pol.chunk_id))}
                  >
                    <Trash2 size={14} />
                  </button>
                </td>
              </tr>
            ))}
            {items.packets.length === 0 && items.policies.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">
                  No custom BYO documents uploaded yet. Upload a customer policy or claim PDF above to preview Cloud DLP &amp; BBox extraction.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
