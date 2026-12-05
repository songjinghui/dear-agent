import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const src = new URL("../src/", import.meta.url);

test("each saved memory exposes its own exact source links beside the memory", async () => {
  const component = await readFile(new URL("MemoryTopicGroups.tsx", src), "utf8");

  assert.match(component, /onOpenSource/);
  assert.match(component, /memory-source-link/);
  assert.match(component, /onClick=\{\(\) => onOpenSource\(ref\)\}/);
  assert.match(component, /from "\.\/memorySourceRefs"/);
});

test("来自日常对话的记忆来源打开对应会话，并等消息载入后定位原消息", async () => {
  const app = await readFile(new URL("App.tsx", src), "utf8");
  const hook = await readFile(new URL("useMemorySourceNavigation.ts", src), "utf8");

  assert.match(hook, /loadNativeSourceConversation/);
  assert.match(hook, /messages\.some\(\(message\) => message\.id === nativeTarget\.messageId\)/);
  assert.match(hook, /openSession\(.*sessionId\)/);
  assert.match(app, /openSession: selectSession/);
  assert.match(app, /messages, navigate, openSession: selectSession/);
});

test("source navigation opens the read-only imported conversation in the chat view", async () => {
  const app = await readFile(new URL("App.tsx", src), "utf8");
  const hook = await readFile(new URL("useMemorySourceNavigation.ts", src), "utf8");

  assert.match(app, /useMemorySourceNavigation/);
  assert.match(app, /memorySourceConversation/);
  assert.match(app, /onOpenSource=\{openMemorySource\}/);
  assert.match(hook, /navigate\("chat"\)/);
  assert.match(hook, /scrollIntoView/);
  assert.match(app, /只读导入会话/);
});

test("memory source links are named by conversation and deduplicated per conversation", async () => {
  const component = await readFile(new URL("MemoryTopicGroups.tsx", src), "utf8");

  assert.match(component, /uniqueMemoryReferences\(item\)/);
  assert.match(component, /session_title/);
  assert.match(component, /aria-label=\{`打开\$\{sourceLabel\(ref, sessionTitles\)\}并定位原消息`\}/);
  assert.doesNotMatch(component, /查看原文/);
  assert.doesNotMatch(component, /ref\.sequence/);
});
