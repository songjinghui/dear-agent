import assert from "node:assert/strict";
import { stripTypeScriptTypes } from "node:module";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import test from "node:test";

const src = new URL("../src/", import.meta.url);

async function loadMemorySourceLoader() {
  const source = await readFile(fileURLToPath(new URL("memorySourceLoader.ts", src)), "utf8");
  const withoutTypeImports = source.replace(/^import type .*\r?\n/m, "");
  const executable = stripTypeScriptTypes(withoutTypeImports, { mode: "strip" });
  return import(`data:text/javascript;base64,${Buffer.from(executable).toString("base64")}`);
}

test("memory source opens the exact imported conversation page without analysis or content matching", async () => {
  const { loadMemorySourceConversation } = await loadMemorySourceLoader();
  const source = { archive_id: "archive-a", session_id: "session-b", message_id: "message-c" };
  const calls = [];
  const location = async (value, request) => {
    assert.deepEqual(value, source);
    assert.equal(typeof request, "function");
    return { messageId: "message-c", offset: 100 };
  };
  const request = async (path) => {
    calls.push(path);
    return {
      session: { id: "session-b", import_id: "archive-a", title: "导入的会话", origin: "imported", updated_at: "2026-01-01" },
      items: [{ id: "message-c", content: "exact" }],
    };
  };
  const result = await loadMemorySourceConversation(source, location, request);

  assert.deepEqual(calls, ["/api/archives/sessions/session-b/messages?limit=100&offset=100"]);
  assert.equal(result.conversation.session.title, "导入的会话");
  assert.equal(result.targetMessageId, "message-c");
  assert.equal(result.conversation.items[0].origin, "imported");
  assert.ok(calls.every((path) => !path.includes("/analysis")));
});

test("the source location resolver asks for the exact archive, session, and message tuple", async () => {
  const sourceCode = await readFile(fileURLToPath(new URL("archiveSourceLocation.ts", src)), "utf8");
  const executable = stripTypeScriptTypes(sourceCode.replace(/^import type .*\r?\n/m, ""), { mode: "strip" });
  const { resolveArchiveSourceLocation } = await import(`data:text/javascript;base64,${Buffer.from(executable).toString("base64")}`);
  const source = { archive_id: "archive-a", session_id: "session-b", message_id: "message-c" };
  const paths = [];
  const resolved = await resolveArchiveSourceLocation(source, async (path) => {
    paths.push(path);
    return { archive_id: "archive-a", session_id: "session-b", id: "message-c", sequence: 9999, page_offset: 100 };
  });

  assert.deepEqual(paths, ["/api/archives/archive-a/sessions/session-b/messages/message-c"]);
  assert.deepEqual(resolved, { messageId: "message-c", offset: 100 }, "offset must come from the server, not sequence");
  await assert.rejects(() => resolveArchiveSourceLocation(source, async () => ({
    archive_id: "archive-a", session_id: "wrong-session", id: "message-c", sequence: 9999, page_offset: 100,
  })), /source key mismatch/i);
});

test("日常对话来源直接读取会话消息，并确认原消息仍在会话中", async () => {
  const { loadNativeSourceConversation } = await loadMemorySourceLoader();
  const source = { kind: "conversation", session_id: "native-session", message_id: "native-message" };
  const calls = [];
  const request = async (path) => {
    calls.push(path);
    return [{ id: "other-message", role: "user", content: "其他消息" }, { id: "native-message", role: "user", content: "原话" }];
  };

  const result = await loadNativeSourceConversation(source, request);

  assert.deepEqual(calls, ["/api/sessions/native-session/messages"]);
  assert.deepEqual(result, { sessionId: "native-session", messageId: "native-message" });
  await assert.rejects(
    () => loadNativeSourceConversation(source, async () => [{ id: "other-message" }]),
    /来源会话或原消息/,
  );
});

test("memory source loader rejects session or message mismatches instead of guessing", async () => {
  const { loadMemorySourceConversation } = await loadMemorySourceLoader();
  const source = { archive_id: "archive-a", session_id: "session-b", message_id: "message-c" };
  const location = async () => ({ messageId: "message-c", offset: 0 });
  await assert.rejects(() => loadMemorySourceConversation(source, location, async () => ({
    session: { id: "session-b", import_id: "wrong-archive" }, items: [{ id: "message-c" }],
  })), /来源会话或原消息/);
  await assert.rejects(() => loadMemorySourceConversation(source, location, async () => ({
    session: { id: "session-b", import_id: "archive-a" }, items: [{ id: "different-message" }],
  })), /来源会话或原消息/);
});
