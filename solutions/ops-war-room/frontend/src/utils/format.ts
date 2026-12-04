/** Formatting, citation parsing, and CSV-injection-safe export helpers. */

export type CitationKind = "EVENT" | "INTEL" | "CVE" | "TECHNIQUE" | "RUNBOOK";

export interface BriefSegment {
  type: "text" | "citation";
  text: string;
  kind?: CitationKind;
  id?: string;
}

const CITATION_RE = /\[(EVENT|INTEL|CVE|TECHNIQUE|RUNBOOK):([A-Za-z0-9._:-]{2,80})\]/g;

export function parseBriefSegments(raw: string): BriefSegment[] {
  const segments: BriefSegment[] = [];
  let cursor = 0;
  let match: RegExpExecArray | null;
  CITATION_RE.lastIndex = 0;

  while ((match = CITATION_RE.exec(raw)) !== null) {
    if (match.index > cursor) {
      segments.push({ type: "text", text: raw.slice(cursor, match.index) });
    }
    segments.push({
      type: "citation",
      text: match[0],
      kind: match[1] as CitationKind,
      id: match[2],
    });
    cursor = match.index + match[0].length;
  }
  if (cursor < raw.length) {
    segments.push({ type: "text", text: raw.slice(cursor) });
  }
  return segments;
}

export function formatUsd(val: number): string {
  if (!Number.isFinite(val)) return "$0.00";
  if (Math.abs(val) < 0.01 && val !== 0) {
    return `$${val.toFixed(4)}`;
  }
  return `$${val.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

export function formatPercent(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return "—";
  return `${Math.round(ratio * 100)}%`;
}

export function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return "0ms";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

/** Escape spreadsheet formula injection triggers (=, +, -, @, tab, CR) and quote RFC 4180 CSV cells. */
export function sanitizeCsvCell(value: unknown): string {
  const raw = String(value ?? "");
  const trimmed = raw.replace(/\r?\n/g, " ");
  const safe = /^[=+\-@\t\r]/.test(trimmed) ? `'${trimmed}` : trimmed;
  return `"${safe.replace(/"/g, '""')}"`;
}

export function buildCsvDocument(headers: string[], rows: unknown[][]): string {
  const headerLine = headers.map(sanitizeCsvCell).join(",");
  const bodyLines = rows.map((row) => row.map(sanitizeCsvCell).join(","));
  return [headerLine, ...bodyLines].join("\r\n") + "\r\n";
}

export function severityLabel(sev: string): string {
  switch (sev) {
    case "P1_CRITICAL":
      return "P1 Critical";
    case "P2_HIGH":
      return "P2 High";
    case "P3_MEDIUM":
      return "P3 Medium";
    case "BENIGN_VERIFY":
      return "Verify Benign";
    default:
      return sev;
  }
}

export function verdictLabel(verdict: string): string {
  switch (verdict) {
    case "CONFIRMED_INCIDENT":
      return "Confirmed Incident";
    case "BENIGN_FALSE_POSITIVE":
      return "Verified Benign (Zero Action)";
    case "NEEDS_VP_ESCALATION":
      return "VP Escalation Required";
    default:
      return verdict;
  }
}
