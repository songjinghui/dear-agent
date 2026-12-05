import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { readFile } from "node:fs/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

async function loadReviewRules() {
  const source = fileURLToPath(new URL("../src/candidateSensitivityReview.ts", import.meta.url));
  const compiler = fileURLToPath(new URL("../node_modules/typescript/bin/tsc", import.meta.url));
  const outputDir = await mkdtemp(join(tmpdir(), "diary-assistant-candidate-review-"));
  try {
    execFileSync(process.execPath, [compiler, "--ignoreConfig", source, "--target", "ES2022", "--module", "ESNext", "--moduleResolution", "Bundler", "--outDir", outputDir, "--skipLibCheck"], { stdio: "pipe" });
    return await import(pathToFileURL(join(outputDir, "candidateSensitivityReview.js")).href);
  } finally {
    await rm(outputDir, { recursive: true, force: true });
  }
}

test("勾选隐私确认后编辑候选内容会立即禁用采纳", async () => {
  const component = await readFile(fileURLToPath(new URL("../src/ArchiveCandidateOrganization.tsx", import.meta.url)), "utf8");
  const app = await readFile(fileURLToPath(new URL("../src/App.tsx", import.meta.url)), "utf8");
  const { invalidateSensitivityReview, isSensitivityReviewCurrent, sensitivityReviewFingerprint } = await loadReviewRules();
  const reviewedFingerprint = sensitivityReviewFingerprint("普通内容", "normal");
  assert.equal(isSensitivityReviewCurrent(reviewedFingerprint, reviewedFingerprint), true);

  const editedFingerprint = sensitivityReviewFingerprint("用户正在接受健康治疗", "normal");
  const afterEdit = invalidateSensitivityReview();
  assert.equal(isSensitivityReviewCurrent(afterEdit, editedFingerprint), false);
  assert.equal(isSensitivityReviewCurrent(reviewedFingerprint, editedFingerprint), false);

  assert.match(component, /我已核对本条敏感级别/);
  assert.match(component, /onChange=\{\(event\) => \{ setReviewedFingerprint\(invalidateSensitivityReview\(\)\); onEdit\(candidate\.id, event\.target\.value\); \}\}/);
  assert.match(component, /disabled=\{!isSensitivityReviewCurrent\(reviewedFingerprint, currentFingerprint\)\}/);
  assert.match(component, /\[candidate\.content, candidate\.sensitivity\]/);
  assert.match(component, /记忆性质<select/);
  assert.match(component, /敏感级别<select/);
  assert.doesNotMatch(component, /采纳本组/);
  assert.match(app, /memory_type: candidate\.memory_type, sensitivity: candidate\.sensitivity/);
});
