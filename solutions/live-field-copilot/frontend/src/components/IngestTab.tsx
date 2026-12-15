import { useState } from "react";
import { FileUp, Search, ShieldCheck } from "lucide-react";
import { searchManuals, uploadManual, uploadSafetyRules } from "../api";
import type {
  DemoMode,
  ManualChunk,
  ManualIngestReport,
  PackSummary,
  SafetyRulesIngestReport,
} from "../types";

interface Props {
  mode: DemoMode;
  packs: PackSummary[];
  selectedPackId: string;
}

export function IngestTab({ mode, packs, selectedPackId }: Props) {
  const [manualPackId, setManualPackId] = useState<string>(selectedPackId);
  const [citationPrefix, setCitationPrefix] = useState<string>("OEM:PLANT-SPEC");
  const [manualFile, setManualFile] = useState<File | null>(null);
  const [manualBusy, setManualBusy] = useState<boolean>(false);
  const [manualError, setManualError] = useState<string>("");
  const [manualReport, setManualReport] = useState<ManualIngestReport | null>(null);

  const [rulesPackId, setRulesPackId] = useState<string>(selectedPackId);
  const [rulesFile, setRulesFile] = useState<File | null>(null);
  const [rulesBusy, setRulesBusy] = useState<boolean>(false);
  const [rulesError, setRulesError] = useState<string>("");
  const [rulesReport, setRulesReport] = useState<SafetyRulesIngestReport | null>(null);

  const [searchPackId, setSearchPackId] = useState<string>(selectedPackId);
  const [searchQuery, setSearchQuery] = useState<string>("480V LOTO lockout tagout breaker torque");
  const [searchBusy, setSearchBusy] = useState<boolean>(false);
  const [searchMode, setSearchMode] = useState<string>("");
  const [searchResults, setSearchResults] = useState<ManualChunk[]>([]);
  const [searchError, setSearchError] = useState<string>("");

  const handleUploadManual = async () => {
    if (!manualFile) return;
    setManualBusy(true);
    setManualError("");
    setManualReport(null);
    try {
      const rep = await uploadManual(manualPackId, manualFile, citationPrefix, mode);
      setManualReport(rep);
    } catch (err) {
      setManualError(err instanceof Error ? err.message : String(err));
    } finally {
      setManualBusy(false);
    }
  };

  const handleUploadRules = async () => {
    if (!rulesFile) return;
    setRulesBusy(true);
    setRulesError("");
    setRulesReport(null);
    try {
      const rep = await uploadSafetyRules(rulesPackId, rulesFile, mode);
      setRulesReport(rep);
    } catch (err) {
      setRulesError(err instanceof Error ? err.message : String(err));
    } finally {
      setRulesBusy(false);
    }
  };

  const handleSearch = async () => {
    if (!searchQuery.trim()) return;
    setSearchBusy(true);
    setSearchError("");
    try {
      const res = await searchManuals(searchPackId, searchQuery.trim(), mode);
      setSearchMode(res.retrieval_mode);
      setSearchResults(res.results);
    } catch (err) {
      setSearchError(err instanceof Error ? err.message : String(err));
    } finally {
      setSearchBusy(false);
    }
  };

  return (
    <div className="stack-lg">
      <div className="grid-2">
        <section className="card stack-md">
          <div>
            <h2 className="card-title">
              <FileUp size={16} /> BYO OEM Manual Upload (.pdf · .md · .txt)
            </h2>
            <p className="card-subtitle">
              Enforces 10 MiB cap, <span className="mono">%PDF-</span> magic-byte verification, pre-storage prompt-injection &amp; Model Armor screening, Cloud DLP PII scrubbing, and optional BigQuery <span className="mono">gemini-embedding-2</span> (3072-d) indexing.
            </p>
          </div>

          <div className="grid-2">
            <div>
              <label className="field-label" htmlFor="ing-manual-pack">Target Field Pack</label>
              <select
                id="ing-manual-pack"
                className="select"
                value={manualPackId}
                onChange={(e) => setManualPackId(e.target.value)}
              >
                {packs.map((p) => (
                  <option key={p.pack_id} value={p.pack_id}>{p.title}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="ing-prefix">Citation Prefix</label>
              <input
                id="ing-prefix"
                className="input"
                value={citationPrefix}
                onChange={(e) => setCitationPrefix(e.target.value)}
              />
            </div>
          </div>

          <div>
            <label className="field-label" htmlFor="ing-manual-file">Manual File</label>
            <input
              id="ing-manual-file"
              type="file"
              accept=".pdf,.md,.txt"
              className="input"
              onChange={(e) => setManualFile(e.target.files?.[0] || null)}
            />
          </div>

          <button
            type="button"
            className="btn btn-primary"
            disabled={manualBusy || !manualFile}
            onClick={() => void handleUploadManual()}
          >
            <FileUp size={14} /> {manualBusy ? "Scanning & Indexing…" : "Upload & Index Manual"}
          </button>

          {manualError && <div className="notice-box notice-error">{manualError}</div>}

          {manualReport && (
            <div className="notice-box notice-sage stack-sm">
              <strong>
                Indexed {manualReport.chunks_added} chunk(s) from {manualReport.filename}
              </strong>
              <div className="kv-grid">
                <span className="kv-key">Citations</span>
                <span className="kv-val mono">{manualReport.citations.join(", ")}</span>
                <span className="kv-key">DLP Mode</span>
                <span className="kv-val mono">
                  {manualReport.dlp_mode} ({manualReport.dlp_findings.length} type(s) redacted)
                </span>
                <span className="kv-key">Model Armor</span>
                <span className="kv-val mono">{manualReport.model_armor_state}</span>
                <span className="kv-key">Index Mode</span>
                <span className="kv-val mono">{manualReport.index_mode}</span>
              </div>
              {manualReport.preview_scrubbed && (
                <p className="manual-content">{manualReport.preview_scrubbed}</p>
              )}
            </div>
          )}
        </section>

        <section className="card stack-md">
          <div>
            <h2 className="card-title">
              <ShieldCheck size={16} /> BYO Safety Rules Overlay (safety_rules.yaml)
            </h2>
            <p className="card-subtitle">
              Customize <span className="mono">safety_confidence_threshold</span> (0.50–0.99), extra <span className="mono">required_ppe</span>, and custom plant rules. Any file setting <span className="mono">allow_unsafe_override: true</span> is rejected with HTTP 400.
            </p>
          </div>

          <div>
            <label className="field-label" htmlFor="ing-rules-pack">Target Field Pack</label>
            <select
              id="ing-rules-pack"
              className="select"
              value={rulesPackId}
              onChange={(e) => setRulesPackId(e.target.value)}
            >
              {packs.map((p) => (
                <option key={p.pack_id} value={p.pack_id}>{p.title}</option>
              ))}
            </select>
          </div>

          <div>
            <label className="field-label" htmlFor="ing-rules-file">YAML Rules File</label>
            <input
              id="ing-rules-file"
              type="file"
              accept=".yaml,.yml"
              className="input"
              onChange={(e) => setRulesFile(e.target.files?.[0] || null)}
            />
          </div>

          <button
            type="button"
            className="btn btn-primary"
            disabled={rulesBusy || !rulesFile}
            onClick={() => void handleUploadRules()}
          >
            <ShieldCheck size={14} /> {rulesBusy ? "Validating…" : "Validate & Apply Safety Rules"}
          </button>

          {rulesError && <div className="notice-box notice-error">{rulesError}</div>}

          {rulesReport && (
            <div className="notice-box notice-sage stack-sm">
              <strong>Applied {rulesReport.filename}</strong>
              <div className="kv-grid">
                <span className="kv-key">allow_unsafe_override</span>
                <span className="kv-val mono">false (enforced)</span>
                <span className="kv-key">Confidence Threshold</span>
                <span className="kv-val mono">{rulesReport.safety_confidence_threshold}</span>
                <span className="kv-key">Required PPE Items</span>
                <span className="kv-val">{rulesReport.required_ppe_count}</span>
                <span className="kv-key">Custom Rules</span>
                <span className="kv-val">{rulesReport.custom_rules_count}</span>
              </div>
            </div>
          )}
        </section>
      </div>

      <section className="card stack-md">
        <div className="row-between">
          <div>
            <h2 className="card-title">
              <Search size={16} /> Hybrid Manual Search Tester (BigQuery RRF / Local Lexical)
            </h2>
            <p className="card-subtitle">
              Query seeded federal OSHA/EPA regulations alongside newly uploaded BYO OEM manuals.
            </p>
          </div>
          {searchMode && <span className="pill pill-slate">{searchMode}</span>}
        </div>

        <div className="inline-form">
          <select
            aria-label="Search pack"
            className="select"
            value={searchPackId}
            onChange={(e) => setSearchPackId(e.target.value)}
          >
            {packs.map((p) => (
              <option key={p.pack_id} value={p.pack_id}>{p.title}</option>
            ))}
          </select>
          <input
            type="text"
            className="input"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                void handleSearch();
              }
            }}
          />
          <button
            type="button"
            className="btn btn-primary"
            disabled={searchBusy}
            onClick={() => void handleSearch()}
          >
            <Search size={14} /> {searchBusy ? "Searching…" : "Search Manuals"}
          </button>
        </div>

        {searchError && <div className="notice-box notice-error">{searchError}</div>}

        <div className="stack-sm">
          {searchResults.map((chunk) => (
            <div key={chunk.chunk_id} className="manual-item">
              <div className="row-between">
                <div>
                  <span className="mono">[{chunk.citation_code}]</span> <strong>{chunk.title}</strong>
                </div>
                <div className="row-wrap">
                  <span className="pill">{chunk.provenance}</span>
                  <span className="mono">score {chunk.score.toFixed(4)}</span>
                </div>
              </div>
              <div className="item-meta">{chunk.source_name}</div>
              <p className="manual-content">{chunk.content.slice(0, 420)}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
