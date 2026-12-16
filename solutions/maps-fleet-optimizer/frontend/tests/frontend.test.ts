import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";

const FRONTEND_ROOT = process.cwd();
const SRC_DIR = path.join(FRONTEND_ROOT, "src");

function listSourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      out.push(...listSourceFiles(full));
    } else if (/\.(ts|tsx)$/.test(entry.name)) {
      out.push(full);
    }
  }
  return out;
}

function runStrictCspAndSecurityAudit(): void {
  const files = listSourceFiles(SRC_DIR);
  assert.ok(files.length >= 13, `Expected >=13 TS/TSX source files, found ${files.length}`);

  const forbiddenPatterns: Array<{ name: string; re: RegExp }> = [
    { name: "inline style={{", re: /style=\{\{/ },
    { name: "dangerouslySetInnerHTML", re: /dangerouslySetInnerHTML/ },
    { name: "innerHTML", re: /\.innerHTML\b/ },
    { name: "outerHTML", re: /\.outerHTML\b/ },
    { name: "localStorage", re: /\blocalStorage\b/ },
    { name: "sessionStorage", re: /\bsessionStorage\b/ },
    { name: "document.write", re: /\bdocument\.write\b/ },
    { name: "eval(", re: /\beval\s*\(/ },
    { name: "legacy LLM ID", re: /gemini-(?:live-)?[23](?:\.[0-9]+)?/i },
  ];

  for (const file of files) {
    const content = fs.readFileSync(file, "utf-8");
    const rel = path.relative(FRONTEND_ROOT, file);
    for (const pat of forbiddenPatterns) {
      assert.equal(pat.re.test(content), false, `CSP/Security violation (${pat.name}) in ${rel}`);
    }
  }

  const indexHtml = fs.readFileSync(path.join(FRONTEND_ROOT, "index.html"), "utf-8");
  assert.equal(/https?:\/\//.test(indexHtml), false, "index.html must not load external CDN scripts/fonts");
  assert.equal(/style=/.test(indexHtml), false, "index.html must not contain inline styles");

  const stylesCss = fs.readFileSync(path.join(SRC_DIR, "styles.css"), "utf-8");
  assert.equal(/@import\s+url\(/i.test(stylesCss), false, "styles.css must not import external CDN stylesheets");
  assert.ok(stylesCss.includes(".tab-pane-hidden"), "styles.css must define .tab-pane-hidden for persistent tab state");

  const appSrc = fs.readFileSync(path.join(SRC_DIR, "App.tsx"), "utf-8");
  assert.ok(appSrc.includes("tab-pane-hidden"), "App.tsx must keep tabs mounted via .tab-pane-hidden");

  const compareSrc = fs.readFileSync(path.join(SRC_DIR, "components", "CompareTab.tsx"), "utf-8");
  assert.ok(
    compareSrc.includes("disabled={m.model_id === synthesisModel}"),
    "CompareTab must disable selecting judge_model === synthesis_model"
  );

  const studioSrc = fs.readFileSync(path.join(SRC_DIR, "components", "DispatchStudioTab.tsx"), "utf-8");
  assert.ok(
    studioSrc.includes("Click 1: Approve Dispatch Plan") && studioSrc.includes("Click 2: Publish &amp; Generate Manifest"),
    "DispatchStudioTab must render explicit two-click dispatch publish controls"
  );
  assert.ok(
    studioSrc.includes("allow_constraint_violation=false"),
    "DispatchStudioTab must surface allow_constraint_violation=false"
  );

  const mapSrc = fs.readFileSync(path.join(SRC_DIR, "components", "RouteMapSVG.tsx"), "utf-8");
  assert.ok(mapSrc.includes("<svg") && mapSrc.includes("<polyline"), "RouteMapSVG must render strict-CSP SVG polylines");
  assert.ok(mapSrc.includes('translate="no"'), 'RouteMapSVG must include Google Maps attribution with translate="no"');

  const ganttSrc = fs.readFileSync(path.join(SRC_DIR, "components", "GanttTimelineSVG.tsx"), "utf-8");
  assert.ok(ganttSrc.includes("<svg") && ganttSrc.includes("<rect"), "GanttTimelineSVG must render strict-CSP SVG bars");

  const pkg = JSON.parse(fs.readFileSync(path.join(FRONTEND_ROOT, "package.json"), "utf-8")) as {
    overrides?: Record<string, string>;
  };
  assert.equal(pkg.overrides?.["@babel/types"], "7.29.14", "package.json must retain Airlock @babel/types pin");

  console.log(
    `PASS: Verified ${files.length} STR-07 frontend TS/TSX files for strict CSP, SVG Route Map & Gantt, Google Maps attribution, two-click publish, zero web storage, zero CDN links, and zero legacy LLM IDs.`
  );
}

runStrictCspAndSecurityAudit();
