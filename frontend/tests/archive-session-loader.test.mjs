import assert from "node:assert/strict";
import { stripTypeScriptTypes } from "node:module";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import test from "node:test";

const src = new URL("../src/", import.meta.url);
const archiveId = "archive-fixture";
const sessionId = "session-fixture";

async function loadArchiveSessionLoader() {
  const source = await readFile(fileURLToPath(new URL("archiveSessionLoader.ts", src)), "utf8");
  const withoutImports = source
    .replace(/^import \{ api \} from "\.\/api";\r?\n/m, "const api = undefined as never;\n")
    .replace(/^import type .*\r?\n/m, "");
  const executable = stripTypeScriptTypes(withoutImports, { mode: "strip" });
  return import(`data:text/javascript;base64,${Buffer.from(executable).toString("base64")}`);
}

test("archive session loader fetches messages and analysis for the supplied session", async () => {
  const { loadArchiveSession } = await loadArchiveSessionLoader();
  const calls = [];
  const request = async (path) => {
    calls.push(path);
    if (path.includes("/messages?")) {
      return { session: { id: sessionId, import_id: archiveId }, items: [], offset: 0, limit: 100, total: 0, summaries: [] };
    }
    return { job: null, candidates: [], organization: null };
  };

  const result = await loadArchiveSession(sessionId, 0, request);

  assert.deepEqual(calls, [
    `/api/archives/sessions/${sessionId}/messages?limit=100&offset=0`,
    `/api/archives/sessions/${sessionId}/analysis`,
  ]);
  assert.equal(result.data.session.id, sessionId);
  assert.deepEqual(result.analysis, { job: null, candidates: [], organization: null });
});

test("archive loading has no identifier-specific branch or hard-coded record IDs", async () => {
  const [loader, app] = await Promise.all([
    readFile(new URL("archiveSessionLoader.ts", src), "utf8"),
    readFile(new URL("App.tsx", src), "utf8"),
  ]);

  const uuidLiteral = /\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b/i;
  assert.doesNotMatch(loader, uuidLiteral);
  assert.doesNotMatch(app, uuidLiteral);
  assert.doesNotMatch(loader, /gemini-takeout-/i);
  assert.doesNotMatch(app, /gemini-takeout-/i);
  assert.doesNotMatch(loader, /if\s*\(\s*sessionId\s*===/);
});
