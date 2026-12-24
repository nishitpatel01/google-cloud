import { useState } from "react";
import { FileUp, Search, Upload } from "lucide-react";
import { searchSpecs, uploadMultipart } from "../api";
import type { DemoMode, PackSummary, SpecChunk } from "../types";

interface Props {
  packs: PackSummary[];
  selectedPackId: string;
  onSelectPack: (packId: string) => void;
  mode: DemoMode;
  onPackUpdated: (packId: string) => void;
  onOpenScenario: (scenarioId: string) => void;
}

export function IngestTab({
  packs,
  selectedPackId,
  onSelectPack,
  mode,
  onPackUpdated,
  onOpenScenario,
}: Props) {
  const [imgFile, setImgFile] = useState<File | null>(null);
  const [imgTitle, setImgTitle] = useState<string>("");
  const [imgLot, setImgLot] = useState<string>("");
  const [imgNote, setImgNote] = useState<string>("");
  const [imgMsg, setImgMsg] = useState<{ ok: boolean; text: string; scenarioId?: string } | null>(null);

  const [yamlFile, setYamlFile] = useState<File | null>(null);
  const [yamlMsg, setYamlMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [specFile, setSpecFile] = useState<File | null>(null);
  const [citePrefix, setCitePrefix] = useState<string>("BYO:SOP");
  const [specMsg, setSpecMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [csvMsg, setCsvMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [query, setQuery] = useState<string>("");
  const [searchResults, setSearchResults] = useState<{ source: string; chunks: SpecChunk[] } | null>(null);
  const [busy, setBusy] = useState<boolean>(false);

  const handleUploadImage = async () => {
    if (!imgFile || !selectedPackId) return;
    setBusy(true);
    setImgMsg(null);
    try {
      const fd = new FormData();
      fd.append("pack_id", selectedPackId);
      fd.append("file", imgFile);
      fd.append("title", imgTitle);
      fd.append("lot_id", imgLot);
      fd.append("operator_note", imgNote);
      fd.append("mode", mode);
      const rep = await uploadMultipart<{
        scenario_id: string;
        quality_metrics: { passed: boolean; width: number; height: number; blur_score: number };
      }>("/api/v1/ingest/image", fd);
      setImgMsg({
        ok: true,
        scenarioId: rep.scenario_id,
        text: `Uploaded ${rep.scenario_id} (${rep.quality_metrics.width}×${rep.quality_metrics.height}, blur=${rep.quality_metrics.blur_score}, quality=${rep.quality_metrics.passed ? "PASS" : "REJECT"}).`,
      });
      setImgFile(null);
      onPackUpdated(selectedPackId);
    } catch (err) {
      setImgMsg({ ok: false, text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleUploadRules = async () => {
    if (!yamlFile || !selectedPackId) return;
    setBusy(true);
    setYamlMsg(null);
    try {
      const fd = new FormData();
      fd.append("pack_id", selectedPackId);
      fd.append("file", yamlFile);
      fd.append("mode", mode);
      const rep = await uploadMultipart<{
        taxonomy_upserted: number;
        confidence_threshold: number;
        aql_minor_limit: number;
      }>("/api/v1/ingest/qc-rules", fd);
      setYamlMsg({
        ok: true,
        text: `Applied rules (taxonomy upserted: ${rep.taxonomy_upserted}, conf=${rep.confidence_threshold}, AQL=${rep.aql_minor_limit}, allow_critical_auto_pass=false).`,
      });
      setYamlFile(null);
      onPackUpdated(selectedPackId);
    } catch (err) {
      setYamlMsg({ ok: false, text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleUploadSpec = async () => {
    if (!specFile || !selectedPackId) return;
    setBusy(true);
    setSpecMsg(null);
    try {
      const fd = new FormData();
      fd.append("pack_id", selectedPackId);
      fd.append("file", specFile);
      fd.append("citation_prefix", citePrefix);
      fd.append("mode", mode);
      const rep = await uploadMultipart<{
        chunks_added: number;
        index_mode: string;
        citations: string[];
      }>("/api/v1/ingest/spec", fd);
      setSpecMsg({
        ok: true,
        text: `Indexed ${rep.chunks_added} chunk(s) (${rep.index_mode}): ${rep.citations.slice(0, 3).join(", ")}`,
      });
      setSpecFile(null);
      onPackUpdated(selectedPackId);
    } catch (err) {
      setSpecMsg({ ok: false, text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleUploadCsv = async () => {
    if (!csvFile || !selectedPackId) return;
    setBusy(true);
    setCsvMsg(null);
    try {
      const fd = new FormData();
      fd.append("pack_id", selectedPackId);
      fd.append("file", csvFile);
      fd.append("mode", mode);
      const rep = await uploadMultipart<{
        rows_ingested: number;
        formula_cells_neutralized: number;
      }>("/api/v1/ingest/batch-csv", fd);
      setCsvMsg({
        ok: true,
        text: `Imported ${rep.rows_ingested} batch row(s) (${rep.formula_cells_neutralized} CSV formula cell(s) neutralized).`,
      });
      setCsvFile(null);
      onPackUpdated(selectedPackId);
    } catch (err) {
      setCsvMsg({ ok: false, text: err instanceof Error ? err.message : String(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleSearch = async () => {
    if (!query.trim() || !selectedPackId) return;
    const res = await searchSpecs(selectedPackId, query.trim(), mode);
    setSearchResults(res);
  };

  return (
    <div className="stack-md">
      <section className="card card-compact row-between">
        <div className="row-wrap">
          <h2 className="card-title">
            <FileUp size={16} /> Sandboxed BYO Data Ingestion
          </h2>
          <span className="pill pill-sage">Magic-Byte · DLP · Injection · Model Armor</span>
        </div>
        <select
          className="select select-auto"
          aria-label="Target Pack"
          value={selectedPackId}
          onChange={(e) => onSelectPack(e.target.value)}
        >
          {packs.map((p) => (
            <option key={p.pack_id} value={p.pack_id}>
              Target: {p.title}
            </option>
          ))}
        </select>
      </section>

      <div className="two-col-grid">
        <section className="card stack-sm">
          <h3 className="card-title">1. Upload Inspection Image (PNG / JPEG / WEBP)</h3>
          <p className="muted">
            Validates magic bytes + extension match, runs the deterministic pre-LLM blur/brightness gate,
            and registers the frame immediately for Workbench inspection.
          </p>
          <input
            type="file"
            accept=".png,.jpg,.jpeg,.webp"
            className="input"
            onChange={(e) => setImgFile(e.target.files?.[0] ?? null)}
          />
          <div className="form-grid">
            <input
              className="input"
              placeholder="Title (optional)"
              value={imgTitle}
              onChange={(e) => setImgTitle(e.target.value)}
            />
            <input
              className="input"
              placeholder="Lot ID (optional)"
              value={imgLot}
              onChange={(e) => setImgLot(e.target.value)}
            />
          </div>
          <input
            className="input"
            placeholder="Operator note (DLP & injection screened)"
            value={imgNote}
            onChange={(e) => setImgNote(e.target.value)}
          />
          <button type="button" className="btn btn-primary" disabled={!imgFile || busy} onClick={handleUploadImage}>
            <Upload size={14} /> Upload &amp; Check Quality
          </button>
          {imgMsg && (
            <div className={`notice-box ${imgMsg.ok ? "notice-success" : "notice-error"} row-between`}>
              <span>{imgMsg.text}</span>
              {imgMsg.scenarioId && (
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => onOpenScenario(imgMsg.scenarioId!)}
                >
                  Open in Workbench
                </button>
              )}
            </div>
          )}
        </section>

        <section className="card stack-sm">
          <h3 className="card-title">2. Upload qc_rules.yaml</h3>
          <p className="muted">
            Upsert defect taxonomy, confidence threshold, AQL minor limit, and quality thresholds.{" "}
            <code className="mono">allow_critical_auto_pass: true</code> is rejected with HTTP 400.
          </p>
          <input
            type="file"
            accept=".yaml,.yml"
            className="input"
            onChange={(e) => setYamlFile(e.target.files?.[0] ?? null)}
          />
          <button type="button" className="btn btn-primary" disabled={!yamlFile || busy} onClick={handleUploadRules}>
            <Upload size={14} /> Apply QC Rules YAML
          </button>
          {yamlMsg && (
            <div className={`notice-box ${yamlMsg.ok ? "notice-success" : "notice-error"}`}>{yamlMsg.text}</div>
          )}
        </section>

        <section className="card stack-sm">
          <h3 className="card-title">3. Upload SOP / Spec Document (PDF / MD / TXT)</h3>
          <p className="muted">
            Enforces <code className="mono">%PDF-</code> magic bytes (&le; 100 pages), scrubs PII via DLP,
            blocks prompt injection, and indexes 3072-d vectors into BigQuery in live mode.
          </p>
          <input
            type="file"
            accept=".pdf,.md,.txt"
            className="input"
            onChange={(e) => setSpecFile(e.target.files?.[0] ?? null)}
          />
          <input
            className="input"
            placeholder="Citation prefix (e.g. BYO:IPC)"
            value={citePrefix}
            onChange={(e) => setCitePrefix(e.target.value)}
          />
          <button type="button" className="btn btn-primary" disabled={!specFile || busy} onClick={handleUploadSpec}>
            <Upload size={14} /> Upload &amp; Index Spec
          </button>
          {specMsg && (
            <div className={`notice-box ${specMsg.ok ? "notice-success" : "notice-error"}`}>{specMsg.text}</div>
          )}
        </section>

        <section className="card stack-sm">
          <h3 className="card-title">4. Upload Batch Manifest (CSV)</h3>
          <p className="muted">
            Imports up to 200 scenario rows with automatic CSV formula-injection neutralization (
            <code className="mono">= + - @ tab CR</code>).
          </p>
          <input
            type="file"
            accept=".csv"
            className="input"
            onChange={(e) => setCsvFile(e.target.files?.[0] ?? null)}
          />
          <button type="button" className="btn btn-primary" disabled={!csvFile || busy} onClick={handleUploadCsv}>
            <Upload size={14} /> Import Batch CSV
          </button>
          {csvMsg && (
            <div className={`notice-box ${csvMsg.ok ? "notice-success" : "notice-error"}`}>{csvMsg.text}</div>
          )}
        </section>
      </div>

      <section className="card stack-sm">
        <h3 className="card-title">
          <Search size={15} /> Test Hybrid eCFR &amp; BYO Spec Retrieval
        </h3>
        <div className="inline-form">
          <input
            className="input"
            placeholder="Search regulatory clauses or uploaded SOPs (e.g. solder bridge nonconforming)"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void handleSearch();
            }}
          />
          <button type="button" className="btn btn-primary" onClick={handleSearch}>
            <Search size={14} /> Search
          </button>
        </div>
        {searchResults && (
          <div className="stack-xs">
            <span className="pill mono">{searchResults.source}</span>
            {searchResults.chunks.map((c) => (
              <div key={c.chunk_id} className="stage-item">
                <div>
                  <div className="stage-label">
                    <span className="mono">[{c.citation_code}]</span> {c.title}
                  </div>
                  <div className="stage-detail">{c.content.slice(0, 220)}…</div>
                </div>
                <span className="mono muted">{c.score.toFixed(4)}</span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
