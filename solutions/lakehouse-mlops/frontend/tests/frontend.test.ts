import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {
  buildCsvDocument,
  formatBytes,
  formatCompactNumber,
  formatDurationMs,
  formatPercent,
  formatUsd,
  sanitizeCsvCell,
} from "../src/utils/format";

const SRC_ROOT = path.resolve(process.cwd(), "src");

function walkSourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      out.push(...walkSourceFiles(full));
    } else if (entry.name.endsWith(".ts") || entry.name.endsWith(".tsx")) {
      out.push(full);
    }
  }
  return out;
}

// 1. Formatters
assert.equal(formatUsd(0.0042), "$0.0042");
assert.equal(formatUsd(1245.5), "$1,245.50");
assert.equal(formatPercent(0.875), "88%");
assert.equal(formatBytes(2 * 1024 * 1024), "2.00 MiB");
assert.equal(formatDurationMs(1420), "1.42s");
assert.equal(formatCompactNumber(1_250_000), "1.25M");
console.log("PASS: currency, percent, byte, compact, and duration formatters");

// 2. Formula-injection-safe CSV export
assert.equal(sanitizeCsvCell("=CMD|' /C calc'!A0"), "\"'=CMD|' /C calc'!A0\"");
assert.equal(sanitizeCsvCell("+SUM(A1:A2)"), "\"'+SUM(A1:A2)\"");
const csv = buildCsvDocument(["Pack", "Formula"], [["retail", "=1+1"]]);
assert.ok(csv.includes("\"'=1+1\""));
console.log("PASS: sanitizeCsvCell and buildCsvDocument neutralize spreadsheet formula injection");

// 3. Strict CSP & security guardrail: ZERO inline styles, innerHTML, or web storage
const files = walkSourceFiles(SRC_ROOT);
assert.ok(files.length >= 12, `Expected >= 12 TS/TSX files, found ${files.length}`);
const forbiddenPatterns: [string, RegExp][] = [
  ["inline style prop (breaks style-src 'self' CSP)", /\bstyle\s*=\s*\{\{/],
  ["dangerouslySetInnerHTML", /\bdangerouslySetInnerHTML\b/],
  ["innerHTML assignment", /\.innerHTML\s*=/],
  ["localStorage access", /\blocalStorage\b/],
  ["sessionStorage access", /\bsessionStorage\b/],
];
for (const file of files) {
  const content = fs.readFileSync(file, "utf-8");
  for (const [label, regex] of forbiddenPatterns) {
    assert.equal(
      regex.test(content),
      false,
      `Security guardrail violation (${label}) in ${path.relative(SRC_ROOT, file)}`
    );
  }
}
console.log("PASS: strict CSP & security guardrail: zero inline styles, innerHTML, or web storage");

// 4. Persistent tab mounting keeps live streams intact across route switches
const appSrc = fs.readFileSync(path.join(SRC_ROOT, "App.tsx"), "utf-8");
assert.ok(appSrc.includes("tab-pane-hidden"), "App.tsx must use persistent tab-pane-hidden mounting");
assert.ok(appSrc.includes('useState<string>("gemini-4-hydrogen")'), "App.tsx must default to gemini-4-hydrogen");
console.log("PASS: persistent tab mounting and Gemini 4 Hydrogen default verified");

// 5. Independent judge selector enforces judge !== synthesis in Analyst & Compare
for (const page of ["AnalystPage.tsx", "ComparePage.tsx"]) {
  const src = fs.readFileSync(path.join(SRC_ROOT, "pages", page), "utf-8");
  assert.ok(
    src.includes("m.model_id !== synthesisModel"),
    `${page} must filter out synthesisModel from judge dropdown`
  );
}
console.log("PASS: independent judge selector enforces judge !== synthesis in Analyst and Compare");

// 6. ROI & Benchmarks exposes Gemini 4 family + Claude Opus 5.5 selector & Gemini 4 leaderboard default
const benchSrc = fs.readFileSync(path.join(SRC_ROOT, "pages", "BenchmarkPage.tsx"), "utf-8");
assert.ok(benchSrc.includes('id="tco-model-select"'), "BenchmarkPage must render #tco-model-select");
assert.ok(benchSrc.includes('useState<"gemini4" | "all">("gemini4")'), "BenchmarkPage must default to gemini4 filter");
assert.ok(benchSrc.includes("Claude Opus 5.5"), "BenchmarkPage must label Claude Opus 5.5 in TCO selector");
console.log("PASS: BenchmarkPage exposes Gemini 4 + Claude Opus 5.5 TCO selector and Gemini 4 default");

console.log("All 6 frontend test suites passed.");
