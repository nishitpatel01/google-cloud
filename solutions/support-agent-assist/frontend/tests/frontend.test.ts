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
  assert.ok(files.length >= 9, `Expected >=9 TS/TSX source files, found ${files.length}`);

  const forbiddenPatterns: Array<{ name: string; re: RegExp }> = [
    { name: "inline style={{", re: /style=\{\{/ },
    { name: "dangerouslySetInnerHTML", re: /dangerouslySetInnerHTML/ },
    { name: "innerHTML", re: /\.innerHTML\b/ },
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

  const supportSrc = fs.readFileSync(path.join(SRC_DIR, "components", "SupportSplitTab.tsx"), "utf-8");
  assert.ok(
    supportSrc.includes("Click 1: Approve Wrap-Up") && supportSrc.includes("Click 2: Execute CRM Wrap-Up"),
    "SupportSplitTab must render explicit two-click CRM approval controls"
  );

  console.log(`PASS: Verified ${files.length} frontend TS/TSX files for strict CSP, zero web storage, and security invariants.`);
}

runStrictCspAndSecurityAudit();
