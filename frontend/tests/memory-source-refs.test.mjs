import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

async function loadSourceRefs() {
  const source = await readFile(new URL("../src/memorySourceRefs.ts", import.meta.url), "utf8");
  const { stripTypeScriptTypes } = await import("node:module");
  const executable = stripTypeScriptTypes(source.replace(/^import type .*\r?\n/gm, ""), { mode: "strip" });
  return import(`data:text/javascript;base64,${Buffer.from(executable).toString("base64")}`);
}

const imported = (overrides = {}) => ({
  archive_id: "archive-a", session_id: "continued-session", message_id: "imported-message",
  sequence: 3, timestamp: "2026-01-01T00:00:00Z", session_title: "续聊的会话", ...overrides,
});
const native = (overrides = {}) => ({
  kind: "conversation", session_id: "continued-session", message_id: "native-message", quote: "原话", ...overrides,
});

test("日常对话形成的记忆保留来源入口", async () => {
  const { uniqueMemoryReferences } = await loadSourceRefs();

  const refs = uniqueMemoryReferences({ source_refs: JSON.stringify([native({ session_id: "native-session" })]) });

  assert.deepEqual(refs.map((ref) => [ref.session_id, ref.message_id]), [["native-session", "native-message"]]);
});

test("同一会话中导入的消息与日常对话的消息各自保留一个入口", async () => {
  const { uniqueMemoryReferences } = await loadSourceRefs();

  const refs = uniqueMemoryReferences({ source_refs: JSON.stringify([imported(), native(), native({ message_id: "later-message" })]) });

  assert.deepEqual(refs.map((ref) => ref.message_id), ["imported-message", "native-message"]);
});

test("同一来源的重复引用合并，并优先保留未删除的入口", async () => {
  const { uniqueMemoryReferences } = await loadSourceRefs();

  const refs = uniqueMemoryReferences({ source_refs: JSON.stringify([
    imported({ message_id: "deleted-message", source_deleted: true }),
    imported({ message_id: "kept-message" }),
    native({ message_id: "deleted-native", source_deleted: true }),
    native({ message_id: "kept-native" }),
  ]) });

  assert.deepEqual(refs.map((ref) => ref.message_id), ["kept-message", "kept-native"]);
});

test("缺少会话或消息标识的来源不展示", async () => {
  const { uniqueMemoryReferences } = await loadSourceRefs();

  const refs = uniqueMemoryReferences({ source_refs: JSON.stringify([
    null, { session_id: "missing-message" }, { message_id: "missing-session" }, native({ archive_id: 7 }),
  ]) });

  assert.deepEqual(refs, []);
  assert.deepEqual(uniqueMemoryReferences({ source_refs: "not json" }), []);
});
