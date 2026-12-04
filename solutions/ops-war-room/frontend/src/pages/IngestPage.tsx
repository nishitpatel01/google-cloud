import { AlertTriangle, CheckCircle2, Lock, ShieldAlert, Upload } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchMCPRegistry, uploadBYOLogs, validateMCPUrl } from "../api/client";
import type {
  IngestUploadResponse,
  MCPRegistryResponse,
  PackSummary,
} from "../types/warroom";

interface IngestPageProps {
  pack: PackSummary | null;
  mode: "replay" | "live";
  onRunningChange: (running: boolean) => void;
}

export function IngestPage({ pack, mode, onRunningChange }: IngestPageProps) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [incidentId, setIncidentId] = useState<string>("");
  const [commitBQ, setCommitBQ] = useState<boolean>(false);
  const [uploadRes, setUploadRes] = useState<IngestUploadResponse | null>(null);
  const [uploading, setUploading] = useState<boolean>(false);
  const [uploadErr, setUploadErr] = useState<string | null>(null);

  const [registry, setRegistry] = useState<MCPRegistryResponse | null>(null);
  const [urlInput, setUrlInput] = useState<string>(
    "https://api.github.com/repos/example/incident-runbooks"
  );
  const [urlResult, setUrlResult] = useState<{
    valid: boolean;
    url: string;
    reason: string;
  } | null>(null);
  const [checkingUrl, setCheckingUrl] = useState<boolean>(false);

  useEffect(() => {
    fetchMCPRegistry()
      .then(setRegistry)
      .catch(() => {
        // Ignore initial load error
      });
  }, []);

  const handleUpload = async () => {
    if (!pack || !selectedFile) return;
    setUploading(true);
    onRunningChange(true);
    setUploadErr(null);
    try {
      const res = await uploadBYOLogs({
        file: selectedFile,
        packId: pack.pack_id,
        incidentId: incidentId || undefined,
        commitToBigQuery: commitBQ,
        mode,
      });
      setUploadRes(res);
    } catch (err) {
      setUploadErr((err as Error).message);
    } finally {
      setUploading(false);
      onRunningChange(false);
    }
  };

  const handleValidateUrl = async (overrideUrl?: string) => {
    const candidate = (overrideUrl ?? urlInput).trim();
    if (!candidate) return;
    setUrlInput(candidate);
    setCheckingUrl(true);
    try {
      const res = await validateMCPUrl(candidate);
      setUrlResult(res);
    } catch (err) {
      setUrlResult({
        valid: false,
        url: candidate,
        reason: (err as Error).message,
      });
    } finally {
      setCheckingUrl(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">BYO Log Ingestion &amp; Declarative MCP Registry</h1>
          <p className="page-subtitle">
            Upload operational JSONL, JSON, CSV, or syslog files for Cloud DLP PII redaction and
            prompt-injection quarantine, and inspect fail-closed SSRF-protected MCP tool connectors.
          </p>
        </div>
      </div>

      <div className="two-col">
        <section className="card stack-md" aria-label="BYO telemetry upload">
          <div className="card-header">
            <h2 className="card-title">
              <Upload size={15} aria-hidden="true" />
              Bring-Your-Own Operational Log Upload
            </h2>
            <span className="badge badge-info">Max 10 MiB · Cloud DLP + Quarantine</span>
          </div>

          <div className="dropzone">
            <Upload size={22} aria-hidden="true" />
            <strong>Select operational log file (.jsonl, .json, .csv, .log, .txt)</strong>
            <input
              type="file"
              accept=".jsonl,.json,.csv,.log,.txt"
              aria-label="Choose operational log file"
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            />
            {selectedFile && (
              <span className="badge badge-verified">
                {selectedFile.name} ({Math.max(1, Math.round(selectedFile.size / 1024))} KiB)
              </span>
            )}
          </div>

          <div className="control-group">
            <label className="control-label" htmlFor="byo-incident-id">
              Optional Target Incident ID (e.g. sec_inc_custom01)
            </label>
            <input
              id="byo-incident-id"
              className="input-control"
              type="text"
              placeholder="Auto-generated if blank"
              value={incidentId}
              onChange={(e) => setIncidentId(e.target.value)}
            />
          </div>

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={commitBQ}
              disabled={mode !== "live"}
              onChange={(e) => setCommitBQ(e.target.checked)}
            />
            Commit sanitized events to BigQuery telemetry table (requires Live Cloud mode)
          </label>

          <div>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!selectedFile || !pack || uploading}
              onClick={handleUpload}
            >
              <Upload size={14} aria-hidden="true" />
              {uploading ? "Scanning & Sanitizing…" : "Scan PII & Quarantine Logs"}
            </button>
          </div>

          {uploadErr && (
            <div className="banner banner-danger" role="alert">
              <span>
                <AlertTriangle size={14} aria-hidden="true" /> {uploadErr}
              </span>
            </div>
          )}

          {uploadRes && (
            <div className="stack-sm">
              <div className="banner banner-verified">
                <span>
                  <CheckCircle2 size={14} aria-hidden="true" /> Parsed{" "}
                  <strong>{uploadRes.parsed_count}</strong> events into{" "}
                  <span className="mono">{uploadRes.incident_id}</span> · PII Findings:{" "}
                  <strong>{uploadRes.dlp_summary.total_findings}</strong> ({uploadRes.dlp_summary.engine})
                </span>
                <span
                  className={`badge ${
                    uploadRes.prompt_injections_found > 0 ? "badge-danger" : "badge-verified"
                  }`}
                >
                  {uploadRes.prompt_injections_found > 0
                    ? `${uploadRes.prompt_injections_found} Injections Quarantined`
                    : "Zero Injections"}
                </span>
              </div>

              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Event</th>
                      <th>Actor / Resource</th>
                      <th>Quarantined Preview</th>
                    </tr>
                  </thead>
                  <tbody>
                    {uploadRes.events_preview.map((ev) => (
                      <tr key={ev.event_id}>
                        <td className="mono">
                          {ev.event_id}
                          {ev.injection_detected && (
                            <div>
                              <span className="badge badge-danger">
                                <ShieldAlert size={11} aria-hidden="true" />
                                Quarantined
                              </span>
                            </div>
                          )}
                        </td>
                        <td className="mono">
                          {ev.actor}
                          <div className="stage-sub">{ev.resource}</div>
                        </td>
                        <td>{ev.quarantined_message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>

        <section className="card stack-md" aria-label="Declarative MCP registry and SSRF guard">
          <div className="card-header">
            <h2 className="card-title">
              <Lock size={15} aria-hidden="true" />
              Declarative MCP Tool Registry &amp; Fail-Closed SSRF Guard
            </h2>
            <span className="badge badge-verified">HTTPS + Domain Allowlist</span>
          </div>

          <div className="stack-sm">
            <label className="control-label" htmlFor="ssrf-url">
              Test Tier-2 External MCP Endpoint Validation
            </label>
            <input
              id="ssrf-url"
              type="url"
              className="input-control"
              value={urlInput}
              onChange={(e) => setUrlInput(e.target.value)}
            />
            <div className="row-wrap">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={checkingUrl}
                onClick={() => handleValidateUrl()}
              >
                Validate Endpoint
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={checkingUrl}
                onClick={() =>
                  handleValidateUrl("http://169.254.169.254/computeMetadata/v1/instance")
                }
              >
                Test GCP Metadata SSRF Probe
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={checkingUrl}
                onClick={() => handleValidateUrl("https://evil-exfil.example.org/mcp")}
              >
                Test Unlisted Domain
              </button>
            </div>
          </div>

          {urlResult && (
            <div className={`banner ${urlResult.valid ? "banner-verified" : "banner-danger"}`}>
              <div>
                <strong>{urlResult.valid ? "Allowed MCP Endpoint" : "Blocked by SSRF Guard"}</strong>
                <div className="stage-sub">{urlResult.reason}</div>
              </div>
              <span className={`badge ${urlResult.valid ? "badge-verified" : "badge-danger"}`}>
                {urlResult.valid ? "PASS" : "DENIED"}
              </span>
            </div>
          )}

          {registry && (
            <>
              <div className="row-wrap">
                <span className="control-label">Allowed Domains:</span>
                {registry.allowed_external_domains.map((dom) => (
                  <span key={dom} className="badge mono">
                    {dom}
                  </span>
                ))}
              </div>

              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Adapter</th>
                      <th>Pack</th>
                      <th>Mode</th>
                      <th>Tier-2 Endpoint Template</th>
                    </tr>
                  </thead>
                  <tbody>
                    {registry.adapters.map((a) => (
                      <tr key={a.adapter_id}>
                        <td>
                          <strong>{a.display_name}</strong>
                          <div className="stage-sub">{a.description}</div>
                        </td>
                        <td className="mono-wrap">{a.pack_id}</td>
                        <td>
                          <span className="badge badge-info">
                            {a.mode} {a.read_only ? "· RO" : ""}
                          </span>
                        </td>
                        <td className="mono-wrap">{a.tier2_endpoint_template}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
