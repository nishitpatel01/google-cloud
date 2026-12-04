import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import {
  buildCsvDocument,
  formatDurationMs,
  formatPercent,
  formatUsd,
  parseBriefSegments,
  sanitizeCsvCell,
  severityLabel,
  verdictLabel,
} from "../src/utils/format";

function runTest(name: string, fn: () => void): void {
  fn();
  console.log(`PASS: ${name}`);
}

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

runTest("parseBriefSegments extracts all citation kinds preserving surrounding text", () => {
  const raw =
    "Confirmed exploit [EVENT:sec_e04] linked to [CVE:CVE-2024-3400] and [TECHNIQUE:T1190] per [RUNBOOK:rb_sec_01] with [INTEL:mitre_t1190].";
  const segs = parseBriefSegments(raw);
  const cites = segs.filter((s) => s.type === "citation");
  assert.equal(cites.length, 5);
  assert.deepEqual(
    cites.map((c) => [c.kind, c.id]),
    [
      ["EVENT", "sec_e04"],
      ["CVE", "CVE-2024-3400"],
      ["TECHNIQUE", "T1190"],
      ["RUNBOOK", "rb_sec_01"],
      ["INTEL", "mitre_t1190"],
    ]
  );
  assert.equal(segs[0].type, "text");
  assert.equal(segs[segs.length - 1].text, ".");
});

runTest("currency, percent, duration, and label formatters handle edge cases", () => {
  assert.equal(formatUsd(0.0072), "$0.0072");
  assert.equal(formatUsd(0.0125), "$0.0125");
  assert.equal(formatUsd(1850), "$1,850.00");
  assert.equal(formatUsd(0), "$0.00");
  assert.equal(formatPercent(0.9125), "91%");
  assert.equal(formatPercent(null), "—");
  assert.equal(formatDurationMs(420), "420ms");
  assert.equal(formatDurationMs(14120), "14.12s");
  assert.equal(severityLabel("P1_CRITICAL"), "P1 Critical");
  assert.equal(verdictLabel("BENIGN_FALSE_POSITIVE"), "Verified Benign (Zero Action)");
});

runTest("sanitizeCsvCell and buildCsvDocument neutralize spreadsheet formula injection", () => {
  assert.equal(sanitizeCsvCell("=cmd|' /C calc'!A0"), `"'=cmd|' /C calc'!A0"`);
  assert.equal(sanitizeCsvCell("+SUM(A1:A5)"), `"'+SUM(A1:A5)"`);
  assert.equal(sanitizeCsvCell("-10+2"), `"'-10+2"`);
  assert.equal(sanitizeCsvCell("@IMPORTXML()"), `"'@IMPORTXML()"`);
  assert.equal(sanitizeCsvCell(`safe "quoted"\nline`), `"""safe ""quoted"" line"""`.slice(2, -2));

  const doc = buildCsvDocument(["Pack", "Formula"], [["secops", "=HYPERLINK(\"http://evil\")"]]);
  assert.ok(doc.includes(`"'=HYPERLINK(""http://evil"")"`));
  assert.ok(doc.endsWith("\r\n"));
});

runTest("strict CSP & security guardrail: zero inline styles, innerHTML, or web storage", () => {
  const srcRoot = path.resolve(process.cwd(), "src");
  const files = walkSourceFiles(srcRoot);
  assert.ok(files.length >= 10, `Expected >=10 source files, found ${files.length}`);

  const forbidden: Array<{ label: string; regex: RegExp }> = [
    { label: "inline React style prop", regex: /\bstyle\s*=\s*\{\{/ },
    { label: "dangerouslySetInnerHTML", regex: /\bdangerouslySetInnerHTML\b/ },
    { label: "innerHTML assignment", regex: /\.innerHTML\b/ },
    { label: "localStorage access", regex: /\blocalStorage\b/ },
    { label: "sessionStorage access", regex: /\bsessionStorage\b/ },
    { label: "eval invocation", regex: /\beval\s*\(/ },
    { label: "new Function constructor", regex: /\bnew\s+Function\s*\(/ },
  ];

  const violations: string[] = [];
  for (const file of files) {
    const content = fs.readFileSync(file, "utf-8");
    const rel = path.relative(srcRoot, file);
    for (const rule of forbidden) {
      if (rule.regex.test(content)) {
        violations.push(`${rel}: forbidden ${rule.label}`);
      }
    }
  }
  assert.deepEqual(violations, [], `Security/CSP violations found:\n${violations.join("\n")}`);
});

runTest("persistent tab mounting keeps live streams intact across route switches", () => {
  const appPath = path.resolve(process.cwd(), "src/App.tsx");
  const appSrc = fs.readFileSync(appPath, "utf-8");
  const matches = appSrc.match(/tab-pane-hidden/g) ?? [];
  assert.ok(matches.length >= 5, "Expected all 5 routes mounted with .tab-pane-hidden");
});

runTest("independent judge selector enforces judge !== synthesis in War Room and Compare", () => {
  for (const page of ["src/pages/WarRoomPage.tsx", "src/pages/ComparePage.tsx"]) {
    const src = fs.readFileSync(path.resolve(process.cwd(), page), "utf-8");
    assert.ok(
      src.includes("m.model_id !== synthesisModel"),
      `${page} must exclude synthesisModel from judge options`
    );
  }
});

console.log("All 6 frontend test suites passed.");
