import { CheckCircle2, Database, FileSpreadsheet, Layers, ShieldCheck, Upload } from "lucide-react";
import { useEffect, useState } from "react";
import {
  fetchPackSchema,
  uploadBYODataset,
  validateMetricsGlossary,
} from "../api/client";
import type {
  ExecutionMode,
  IngestUploadResponse,
  MetricsValidationResponse,
  PackSummary,
  SchemaResponse,
} from "../types/lakehouse";
import { formatBytes } from "../utils/format";

interface IngestPageProps {
  pack: PackSummary | null;
  mode: ExecutionMode;
}

const SAMPLE_METRICS_YAML = `glossary:
  net_margin_pct:
    formula: "SAFE_DIVIDE(SUM(gross_margin_usd), SUM(sale_price_usd)) * 100"
    unit: "percent"
    notes: "Use revenue-weighted SUM/SUM, never unweighted AVG"
  return_rate_pct:
    formula: "SAFE_DIVIDE(COUNTIF(order_status = 'Returned'), COUNT(*)) * 100"
    unit: "percent"
join_rules:
  - "Pre-aggregate child order_items in a CTE before joining parent dimensions."
`;

export function IngestPage({ pack, mode }: IngestPageProps) {
  const [schema, setSchema] = useState<SchemaResponse | null>(null);
  const [datasetOverride, setDatasetOverride] = useState<string>("");
  const [loadingSchema, setLoadingSchema] = useState<boolean>(false);
  const [schemaError, setSchemaError] = useState<string>("");

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [loadToBq, setLoadToBq] = useState<boolean>(false);
  const [uploadResult, setUploadResult] = useState<IngestUploadResponse | null>(null);
  const [uploadError, setUploadError] = useState<string>("");
  const [uploading, setUploading] = useState<boolean>(false);

  const [metricsYaml, setMetricsYaml] = useState<string>(SAMPLE_METRICS_YAML);
  const [metricsResult, setMetricsResult] = useState<MetricsValidationResponse | null>(null);
  const [metricsError, setMetricsError] = useState<string>("");

  const inspectSchema = async (customDs?: string) => {
    if (!pack) return;
    setLoadingSchema(true);
    setSchemaError("");
    try {
      const res = await fetchPackSchema(pack.pack_id, {
        datasetId: customDs || undefined,
        mode,
      });
      setSchema(res);
    } catch (err) {
      setSchemaError((err as Error).message);
    } finally {
      setLoadingSchema(false);
    }
  };

  useEffect(() => {
    inspectSchema();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pack, mode]);

  const handleUpload = async () => {
    if (!selectedFile) return;
    setUploading(true);
    setUploadError("");
    try {
      const res = await uploadBYODataset(selectedFile, {
        loadToBigQuery: loadToBq && mode === "live",
        mode,
      });
      setUploadResult(res);
    } catch (err) {
      setUploadError((err as Error).message);
    } finally {
      setUploading(false);
    }
  };

  const handleValidateMetrics = async () => {
    setMetricsError("");
    try {
      const res = await validateMetricsGlossary(metricsYaml);
      setMetricsResult(res);
    } catch (err) {
      setMetricsResult(null);
      setMetricsError((err as Error).message);
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h1 className="page-title">BYO BigQuery Dataset, BigLake Parquet &amp; Semantic metrics.yaml</h1>
          <p className="page-subtitle">
            Introspect live BigQuery <code className="mono">INFORMATION_SCHEMA</code> &amp; BigLake
            Parquet tables, scan custom
            CSV/Parquet uploads with Cloud DLP PII redaction, and validate semantic business formulas.
          </p>
        </div>
      </div>

      <section className="card stack-md" aria-label="Schema and BigLake catalog inspector">
        <div className="card-header">
          <h2 className="card-title">
            <Database size={14} aria-hidden="true" />
            Live INFORMATION_SCHEMA &amp; BigLake Open Catalog
          </h2>
          {schema && (
            <div className="row-wrap">
              <span className="badge badge-info">Dataset: {schema.dataset_id}</span>
              <span className="badge">{schema.source}</span>
            </div>
          )}
        </div>

        <div className="control-bar-flush">
          <div className="control-group control-group-grow">
            <label className="control-label" htmlFor="byo-dataset-input">
              Bind Custom BigQuery Dataset ID (Optional · Day-1 Zero-Code Onboarding)
            </label>
            <input
              id="byo-dataset-input"
              type="text"
              className="text-input"
              value={datasetOverride}
              onChange={(e) => setDatasetOverride(e.target.value)}
              placeholder="Leave blank for active pack dataset, or enter your own dataset_id..."
            />
          </div>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => inspectSchema(datasetOverride.trim())}
            disabled={loadingSchema}
          >
            {loadingSchema ? "Introspecting..." : "Introspect Schema"}
          </button>
        </div>

        {schemaError && (
          <div className="banner banner-danger" role="alert">
            <span>{schemaError}</span>
          </div>
        )}

        {schema && (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Table</th>
                  <th>Type</th>
                  <th>Columns</th>
                  <th>Key Fields</th>
                </tr>
              </thead>
              <tbody>
                {schema.tables.map((t) => (
                  <tr key={t.table_name}>
                    <td className="mono">{t.table_name}</td>
                    <td>
                      <span className={`badge ${t.is_biglake_parquet ? "badge-info" : ""}`}>
                        {t.is_biglake_parquet && <Layers size={11} aria-hidden="true" />}
                        {t.is_biglake_parquet ? "BigLake Parquet" : t.table_type}
                      </span>
                    </td>
                    <td>{t.columns.length}</td>
                    <td className="mono">
                      {t.columns
                        .slice(0, 6)
                        .map((c) => `${c.name}:${c.data_type}`)
                        .join(", ")}
                      {t.columns.length > 6 ? " …" : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <div className="two-col">
        <section className="card stack-sm" aria-label="BYO CSV and Parquet upload with DLP">
          <div className="card-header">
            <h2 className="card-title">
              <FileSpreadsheet size={14} aria-hidden="true" />
              BYO CSV / Apache Parquet Upload + Cloud DLP Redaction
            </h2>
            <span className="badge badge-verified">
              <ShieldCheck size={11} aria-hidden="true" />
              10 MiB Cap · Auto PII Scrub
            </span>
          </div>

          <input
            type="file"
            accept=".csv,.parquet"
            aria-label="Upload CSV or Parquet file"
            onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
          />

          <label className="checkbox-row">
            <input
              type="checkbox"
              checked={loadToBq}
              disabled={mode !== "live"}
              onChange={(e) => setLoadToBq(e.target.checked)}
            />
            Load DLP-redacted table into BigQuery (Live Cloud mode only)
          </label>

          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={handleUpload}
            disabled={!selectedFile || uploading}
          >
            <Upload size={13} aria-hidden="true" />
            {uploading ? "Scanning with DLP..." : "Validate & Scan with Cloud DLP"}
          </button>

          {uploadError && (
            <div className="banner banner-danger" role="alert">
              <span>{uploadError}</span>
            </div>
          )}

          {uploadResult && (
            <div className="option-card">
              <div className="row-wrap">
                <span className="badge badge-verified">
                  {uploadResult.total_rows.toLocaleString("en-US")} rows · {uploadResult.format.toUpperCase()}
                </span>
                <span className="badge">{formatBytes(uploadResult.size_bytes)}</span>
                <span className={`badge ${uploadResult.pii_findings_total > 0 ? "badge-modeled" : "badge-verified"}`}>
                  PII Scrubbed: {uploadResult.pii_findings_total} ({uploadResult.dlp_engine})
                </span>
              </div>
              <div className="stage-sub mono">Target: {uploadResult.target_table}</div>
            </div>
          )}
        </section>

        <section className="card stack-sm" aria-label="Semantic metrics.yaml glossary validator">
          <div className="card-header">
            <h2 className="card-title">Semantic metrics.yaml Business Glossary</h2>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={handleValidateMetrics}
            >
              <CheckCircle2 size={13} aria-hidden="true" />
              Validate Glossary
            </button>
          </div>
          <textarea
            aria-label="Semantic metrics.yaml definition"
            className="textarea-control"
            value={metricsYaml}
            onChange={(e) => setMetricsYaml(e.target.value)}
          />
          {metricsError && (
            <div className="banner banner-danger" role="alert">
              <span>{metricsError}</span>
            </div>
          )}
          {metricsResult && (
            <div className="banner banner-verified">
              <span>
                Valid semantic glossary: <strong>{metricsResult.metric_count}</strong> verified KPI
                formulas and <strong>{metricsResult.join_rules.length}</strong> anti-fan-out join
                rule(s).
              </span>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
