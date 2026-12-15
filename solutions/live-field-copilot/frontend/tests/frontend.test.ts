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
  assert.ok(files.length >= 12, `Expected >=12 TS/TSX source files, found ${files.length}`);

  const forbiddenPatterns: Array<{ name: string; re: RegExp }> = [
    { name: "inline style={{", re: /style=\{\{/ },
    { name: "dangerouslySetInnerHTML", re: /dangerouslySetInnerHTML/ },
    { name: "innerHTML", re: /\.innerHTML\b/ },
    { name: "outerHTML", re: /\.outerHTML\b/ },
    { name: "localStorage", re: /\blocalStorage\b/ },
    { name: "sessionStorage", re: /\bsessionStorage\b/ },
    { name: "document.write", re: /\bdocument\.write\b/ },
    { name: "eval(", re: /\beval\s*\(/ },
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

  const compareSrc = fs.readFileSync(path.join(SRC_DIR, "components", "CompareTab.tsx"), "utf-8");
  assert.ok(
    compareSrc.includes("disabled={m.model_id === synthesisModel}"),
    "CompareTab must disable selecting judge_model === synthesis_model"
  );

  const hudSrc = fs.readFileSync(path.join(SRC_DIR, "components", "FieldHudTab.tsx"), "utf-8");
  assert.ok(
    hudSrc.includes("Click 1: Approve EHS Sign-Off") && hudSrc.includes("Click 2: Finalize &amp; Certify"),
    "FieldHudTab must render explicit two-click EHS sign-off controls"
  );
  assert.ok(
    hudSrc.includes("allow_unsafe_override=false"),
    "FieldHudTab must surface the allow_unsafe_override=false safety interlock guarantee"
  );

  const bboxSrc = fs.readFileSync(path.join(SRC_DIR, "components", "CameraBBoxSVG.tsx"), "utf-8");
  assert.ok(
    bboxSrc.includes("<svg") && bboxSrc.includes("<rect"),
    "CameraBBoxSVG must render clickable bounding boxes via strict-CSP SVG elements"
  );

  const pkg = JSON.parse(fs.readFileSync(path.join(FRONTEND_ROOT, "package.json"), "utf-8")) as {
    overrides?: Record<string, string>;
  };
  assert.equal(pkg.overrides?.["@babel/types"], "7.29.14", "package.json must retain Airlock @babel/types pin");

  console.log(
    `PASS: Verified ${files.length} STR-06 frontend TS/TSX files for strict CSP, SVG BBoxes, two-click EHS sign-off, zero web storage, and zero CDN links.`
  );
}

runStrictCspAndSecurityAudit();
