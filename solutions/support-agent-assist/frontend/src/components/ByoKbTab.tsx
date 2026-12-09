import React, { useEffect, useRef, useState } from "react";
import { Database, FileUp, ShieldCheck, Sparkles, Trash2 } from "lucide-react";
import { deleteBYOChunk, fetchBYOChunks, uploadBYOFile } from "../api/client";
import type { BYOUploadResponse, DemoMode, PackDetail } from "../types/api";

interface ByoKbTabProps {
  pack: PackDetail;
  mode: DemoMode;
  onChunksChanged: () => void;
}

export const ByoKbTab: React.FC<ByoKbTabProps> = ({ pack, mode, onChunksChanged }) => {
  const [topic, setTopic] = useState<string>("custom_enterprise_sop");
  const [byoChunks, setByoChunks] = useState<
    Array<{
      chunk_id: string;
      pack_id: string;
      doc_title: string;
      section: string;
      topic: string;
      content: string;
      keywords: string[];
      data_origin: string;
    }>
  >([]);
  const [lastUpload, setLastUpload] = useState<BYOUploadResponse | null>(null);
  const [busy, setBusy] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string>("");
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const loadChunks = () => {
    fetchBYOChunks(pack.pack_id)
      .then((res) => setByoChunks(res.chunks))
      .catch((err) => setErrorMsg((err as Error).message));
  };

  useEffect(() => {
    loadChunks();
    setLastUpload(null);
    setErrorMsg("");
  }, [pack.pack_id]);

  const submitFile = async (file: File) => {
    setBusy(true);
    setErrorMsg("");
    try {
      const resp = await uploadBYOFile(pack.pack_id, topic, mode, file);
      setLastUpload(resp);
      loadChunks();
      onChunksChanged();
    } catch (err) {
      setErrorMsg((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const handleSampleUpload = async () => {
    const sampleMd = [
      "# Enterprise Premier SLA & Hardware Replacement Addendum",
      "",
      "## Section 4.1 · Expedited Swap Eligibility",
      "Customers on Premier Support Tier experiencing Error Code PRM-904 qualify for next-business-day advance hardware replacement after L2 diagnostics confirm power-rail failure.",
      "",
      "## Section 4.2 · Internal Escalation Contact (PII Test)",
      "Escalate unresolved PRM-904 cases to ops-lead@example.com or desk phone 415-555-0192. Never store customer SSN 123-45-6789 in support notes.",
    ].join("\n");
    const sampleFile = new File([sampleMd], "premier_sla_addendum.md", {
      type: "text/markdown",
    });
    await submitFile(sampleFile);
  };

  const handleDelete = async (chunkId: string) => {
    setBusy(true);
    setErrorMsg("");
    try {
      await deleteBYOChunk(chunkId);
      loadChunks();
      onChunksChanged();
    } catch (err) {
      setErrorMsg((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="split-grid">
      {/* LEFT: BYO Document Upload + Cloud DLP Redaction Preview */}
      <section className="card">
        <div className="card-header">
          <h2 className="card-title">
            <FileUp size={18} /> Bring Your Own KB &amp; SOPs (Cloud DLP Scrubbed)
          </h2>
          <span className="badge badge-slate">.md · .txt · .csv · .json (&le;2 MiB)</span>
        </div>

        <p className="muted-text">
          Upload your own troubleshooting runbooks, billing policies, or regulatory SOPs. Every upload is
          automatically scanned and redacted for PII/PCI/API keys before chunking and becomes immediately citable
          as <span className="kb-cite-chip">[KB:BYO-...]</span> in the Support Portal.
        </p>

        <div className="form-row">
          <div className="form-field">
            <label htmlFor="byo-topic-input">Target SOP Topic Tag</label>
            <input
              id="byo-topic-input"
              type="text"
              className="text-input"
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
            />
          </div>
        </div>

        <div className="spacer-sm" />
        <div className="form-row">
          <input
            ref={fileInputRef}
            type="file"
            accept=".md,.txt,.csv,.json"
            className="file-input-hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void submitFile(f);
              e.target.value = "";
            }}
          />
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => fileInputRef.current?.click()}
            disabled={busy}
          >
            <FileUp size={14} /> {busy ? "Scanning & Indexing..." : "Upload SOP Document"}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={handleSampleUpload}
            disabled={busy}
          >
            <Sparkles size={14} /> Test Sample SOP with PII Redaction
          </button>
        </div>

        {errorMsg && (
          <>
            <div className="spacer-sm" />
            <div className="alert-error">{errorMsg}</div>
          </>
        )}

        {lastUpload && (
          <>
            <div className="spacer-md" />
            <div className="verdict-banner deflected">
              <div>
                <strong>
                  <ShieldCheck size={15} /> Ingested {lastUpload.filename} ({lastUpload.chunks_created} chunks)
                </strong>
                <div className="muted-text">
                  DLP Engine: {lastUpload.dlp_summary.engine_used} · Redacted{" "}
                  {lastUpload.dlp_summary.findings_count} sensitive item(s) · BigQuery Indexed:{" "}
                  {lastUpload.indexed_in_bigquery ? "Yes (gemini-embedding-2)" : "Session Hybrid RRF"}
                </div>
              </div>
              {lastUpload.dlp_summary.info_types.length > 0 && (
                <span className="badge badge-slate">
                  {lastUpload.dlp_summary.info_types.join(", ")}
                </span>
              )}
            </div>
            <div className="section-label">DLP-Scrubbed Document Preview</div>
            <div className="reply-box">{lastUpload.preview_scrubbed_excerpt}</div>
          </>
        )}

        <div className="section-label">Active Session BYO Chunks ({byoChunks.length})</div>
        {byoChunks.length === 0 ? (
          <div className="card-subtle muted-text">
            No custom BYO documents uploaded for this pack yet. Click &ldquo;Test Sample SOP with PII Redaction&rdquo;
            above to see Cloud DLP redaction and instant citation grounding.
          </div>
        ) : (
          <div className="data-table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Chunk ID</th>
                  <th>Document &amp; Section</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {byoChunks.map((ch) => (
                  <tr key={ch.chunk_id}>
                    <td>
                      <span className="kb-cite-chip">{ch.chunk_id}</span>
                    </td>
                    <td>
                      <strong>{ch.doc_title}</strong>
                      <div className="muted-text">{ch.section}</div>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => handleDelete(ch.chunk_id)}
                        disabled={busy}
                      >
                        <Trash2 size={13} /> Remove
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* RIGHT: Curated Real Public Corpus Explorer */}
      <aside className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Database size={18} /> Grounded Knowledge Base Corpus ({pack.kb_chunks.length} Chunks)
          </h2>
          <span className="badge badge-sage">{pack.public_data_badge}</span>
        </div>

        <div className="data-table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Chunk ID</th>
                <th>Document &amp; Source</th>
                <th>Origin &amp; License</th>
              </tr>
            </thead>
            <tbody>
              {pack.kb_chunks.map((ch) => (
                <tr key={ch.chunk_id}>
                  <td>
                    <span className="kb-cite-chip">{ch.chunk_id}</span>
                  </td>
                  <td>
                    <strong>{ch.doc_title}</strong>
                    <div className="muted-text">{ch.section}</div>
                    <div className="muted-text">{ch.excerpt}</div>
                  </td>
                  <td>
                    <span
                      className={`badge ${
                        ch.data_origin === "REAL_PUBLIC"
                          ? "badge-sage"
                          : ch.data_origin === "BYO_UPLOAD"
                            ? "badge-terracotta"
                            : "badge-slate"
                      }`}
                    >
                      {ch.data_origin}
                    </span>
                    <div className="muted-text">{ch.license}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </aside>
    </div>
  );
};
