import { useState } from "react";
import { ExternalLink, FileUp, MapPin, Search, ShieldCheck } from "lucide-react";
import { searchPlaces, searchPolicies, uploadIngestFile } from "../api";
import type { DemoMode, PackSummary, PolicyChunk } from "../types";

interface Props {
  mode: DemoMode;
  packs: PackSummary[];
  selectedPackId: string;
  onPackUpdated: () => void;
}

export function IngestTab({ mode, packs, selectedPackId, onPackUpdated }: Props) {
  const [targetPack, setTargetPack] = useState<string>(selectedPackId || packs[0]?.pack_id || "");
  const effectivePack = targetPack || selectedPackId || packs[0]?.pack_id || "";

  const [techFile, setTechFile] = useState<File | null>(null);
  const [stopsFile, setStopsFile] = useState<File | null>(null);
  const [rulesFile, setRulesFile] = useState<File | null>(null);
  const [policyFile, setPolicyFile] = useState<File | null>(null);
  const [citationPrefix, setCitationPrefix] = useState("SOP:BYO");
  const [busy, setBusy] = useState<string>("");
  const [report, setReport] = useState<string>("");
  const [error, setError] = useState<string>("");

  const [policyQuery, setPolicyQuery] = useState("FMCSA 30 minute break or IV infusion qualification");
  const [policyHits, setPolicyHits] = useState<PolicyChunk[]>([]);
  const [policySource, setPolicySource] = useState("");

  const [placeQuery, setPlaceQuery] = useState("Medical Center");
  const [placeHits, setPlaceHits] = useState<Array<{ title: string; uri: string; source: string; address?: string }>>([]);
  const [placeSource, setPlaceSource] = useState("");

  const handleUpload = async (
    endpoint: "technicians" | "stops" | "dispatch-rules" | "policy",
    file: File | null
  ) => {
    if (!file || !effectivePack) return;
    setBusy(endpoint);
    setError("");
    setReport("");
    try {
      const res = await uploadIngestFile(
        endpoint,
        effectivePack,
        file,
        mode,
        endpoint === "policy" ? citationPrefix : undefined
      );
      setReport(JSON.stringify(res, null, 2));
      onPackUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy("");
    }
  };

  const runPolicySearch = async () => {
    if (!effectivePack || !policyQuery.trim()) return;
    setError("");
    try {
      const data = await searchPolicies(effectivePack, policyQuery, mode);
      setPolicyHits(data.results);
      setPolicySource(data.source);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const runPlaceSearch = async () => {
    if (!effectivePack || !placeQuery.trim()) return;
    setError("");
    try {
      const data = await searchPlaces(effectivePack, placeQuery, mode);
      setPlaceHits(data.results);
      setPlaceSource(data.source);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="stack-md">
      <div className="card row-between">
        <div>
          <h2 className="card-title">
            <FileUp size={16} /> BYO Fleet Roster, Stops CSV, Dispatch Rules YAML &amp; Policy Documents
          </h2>
          <p className="muted">
            Every upload enforces filename traversal protection, CSV formula-injection neutralization (<code>= + - @</code>), Cloud DLP scrubbing, prompt-injection &amp; Model Armor screening, and hard rejection of <code>allow_constraint_violation: true</code>.
          </p>
        </div>
        <div className="row-wrap">
          <select
            className="select"
            aria-label="Target industry pack for upload"
            value={effectivePack}
            onChange={(e) => setTargetPack(e.target.value)}
          >
            {packs.map((p) => (
              <option key={p.pack_id} value={p.pack_id}>
                {p.title}
              </option>
            ))}
          </select>
          <span className="pill pill-sage">
            <ShieldCheck size={12} /> allow_constraint_violation=false
          </span>
        </div>
      </div>

      {error && <div className="notice-box notice-error">{error}</div>}
      {report && (
        <div className="notice-box notice-success">
          <strong>Ingestion succeeded:</strong>
          <pre className="digest-box mono">{report}</pre>
        </div>
      )}

      <div className="two-col-grid">
        <div className="card stack-sm">
          <h3 className="card-title">1. Technicians / Vehicles CSV</h3>
          <p className="muted">
            Columns: <code>vehicle_id, name, role, shift_start_min (or HH:MM), shift_end_min, skills, capacity_kg</code>
          </p>
          <div className="inline-form">
            <input
              type="file"
              accept=".csv"
              className="input"
              onChange={(e) => setTechFile(e.target.files?.[0] ?? null)}
            />
            <button
              type="button"
              className="btn btn-primary"
              disabled={!techFile || busy === "technicians"}
              onClick={() => void handleUpload("technicians", techFile)}
            >
              {busy === "technicians" ? "Uploading…" : "Upload CSV"}
            </button>
          </div>
        </div>

        <div className="card stack-sm">
          <h3 className="card-title">2. Visit Stops CSV</h3>
          <p className="muted">
            Columns: <code>stop_id, title, location_name, lat, lng, window_open_min, window_close_min, service_min, required_skills</code>
          </p>
          <div className="inline-form">
            <input
              type="file"
              accept=".csv"
              className="input"
              onChange={(e) => setStopsFile(e.target.files?.[0] ?? null)}
            />
            <button
              type="button"
              className="btn btn-primary"
              disabled={!stopsFile || busy === "stops"}
              onClick={() => void handleUpload("stops", stopsFile)}
            >
              {busy === "stops" ? "Uploading…" : "Upload CSV"}
            </button>
          </div>
        </div>

        <div className="card stack-sm">
          <h3 className="card-title">3. Dispatch Rules YAML</h3>
          <p className="muted">
            Supports <code>avg_urban_mph</code>, <code>default_cost_per_mile_usd</code>, <code>default_hourly_rate_usd</code>, and custom <code>policies</code>. Setting <code>allow_constraint_violation: true</code> returns HTTP 400.
          </p>
          <div className="inline-form">
            <input
              type="file"
              accept=".yaml,.yml"
              className="input"
              onChange={(e) => setRulesFile(e.target.files?.[0] ?? null)}
            />
            <button
              type="button"
              className="btn btn-primary"
              disabled={!rulesFile || busy === "dispatch-rules"}
              onClick={() => void handleUpload("dispatch-rules", rulesFile)}
            >
              {busy === "dispatch-rules" ? "Validating…" : "Apply YAML"}
            </button>
          </div>
        </div>

        <div className="card stack-sm">
          <h3 className="card-title">4. SOP Policy Document (.pdf / .md / .txt)</h3>
          <div className="inline-form">
            <input
              type="text"
              className="input"
              value={citationPrefix}
              onChange={(e) => setCitationPrefix(e.target.value)}
              placeholder="Citation prefix (e.g. SOP:BYO)"
              aria-label="Citation prefix"
            />
            <input
              type="file"
              accept=".pdf,.md,.txt"
              className="input"
              onChange={(e) => setPolicyFile(e.target.files?.[0] ?? null)}
            />
            <button
              type="button"
              className="btn btn-primary"
              disabled={!policyFile || busy === "policy"}
              onClick={() => void handleUpload("policy", policyFile)}
            >
              {busy === "policy" ? "Indexing…" : "Index Policy"}
            </button>
          </div>
        </div>
      </div>

      <div className="two-col-grid">
        <div className="card stack-sm">
          <h3 className="card-title">
            <Search size={15} /> Hybrid Policy RRF Search Tester
          </h3>
          <div className="inline-form">
            <input
              type="text"
              className="input"
              value={policyQuery}
              onChange={(e) => setPolicyQuery(e.target.value)}
              placeholder="Search FMCSA/CMS/FDA/SOP clauses…"
            />
            <button type="button" className="btn" onClick={() => void runPolicySearch()}>
              <Search size={13} /> Search
            </button>
          </div>
          {policySource && <span className="muted">Source: {policySource}</span>}
          {policyHits.map((ch) => (
            <div key={ch.chunk_id} className="unit-card">
              <div className="row-between">
                <strong className="mono">[{ch.citation_code}]</strong>
                <span className="pill">{ch.provenance}</span>
              </div>
              <div>{ch.title}</div>
              <div className="muted">{ch.content.slice(0, 220)}…</div>
            </div>
          ))}
        </div>

        <div className="card stack-sm">
          <h3 className="card-title">
            <MapPin size={15} /> Google Maps Places Search Tester
          </h3>
          <div className="inline-form">
            <input
              type="text"
              className="input"
              value={placeQuery}
              onChange={(e) => setPlaceQuery(e.target.value)}
              placeholder="Search hospital, clinic, or hub…"
            />
            <button type="button" className="btn" onClick={() => void runPlaceSearch()}>
              <Search size={13} /> Search
            </button>
          </div>
          {placeSource && (
            <div className="row-between">
              <span className="muted">Source: {placeSource}</span>
              <span className="maps-attribution" translate="no">
                Map data © Google
              </span>
            </div>
          )}
          {placeHits.map((pl, idx) => (
            <div key={`${pl.uri}-${idx}`} className="unit-card row-between">
              <div>
                <strong>{pl.title}</strong>
                {pl.address && <div className="muted">{pl.address}</div>}
              </div>
              <a href={pl.uri} target="_blank" rel="noopener noreferrer" className="citation-chip">
                Maps <ExternalLink size={10} />
              </a>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
