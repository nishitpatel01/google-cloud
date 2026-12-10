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
  assert.ok(files.length >= 11, `Expected >=11 TS/TSX source files, found ${files.length}`);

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
      assert.equal(
        pat.re.test(content),
        false,
        `CSP/Security violation (${pat.name}) in ${rel}`
      );
    }
  }

  const indexHtml = fs.readFileSync(path.join(FRONTEND_ROOT, "index.html"), "utf-8");
  assert.equal(/https?:\/\//.test(indexHtml), false, "index.html must not load external CDN scripts/fonts");
  assert.equal(/style=/.test(indexHtml), false, "index.html must not contain inline styles");

  const compareSrc = fs.readFileSync(path.join(SRC_DIR, "components", "CompareTab.tsx"), "utf-8");
  assert.ok(
    compareSrc.includes("disabled={m.model_id === synthesisModel}"),
    "CompareTab must disable selecting judge_model === synthesis_model"
  );

  const wbSrc = fs.readFileSync(path.join(SRC_DIR, "components", "WorkbenchTab.tsx"), "utf-8");
  assert.ok(
    wbSrc.includes("Click 1: Approve Decision") && wbSrc.includes("Click 2: Finalize"),
    "WorkbenchTab must render explicit two-click reviewer sign-off controls"
  );

  const bboxSrc = fs.readFileSync(
    path.join(SRC_DIR, "components", "BBoxDocumentViewerSVG.tsx"),
    "utf-8"
  );
  assert.ok(
    bboxSrc.includes("<svg") && bboxSrc.includes("<rect"),
    "BBoxDocumentViewerSVG must render clickable bounding boxes via strict-CSP SVG elements"
  );

  console.log(
    `PASS: Verified ${files.length} frontend TS/TSX files for strict CSP, SVG BBoxes, zero web storage, and security invariants.`
  );
}

runStrictCspAndSecurityAudit();
