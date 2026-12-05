import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const replySource = await readFile(
  new URL("../src/AssistantReply.tsx", import.meta.url),
  "utf8",
);
const appSource = await readFile(new URL("../src/App.tsx", import.meta.url), "utf8");
const chatMessageSource = await readFile(new URL("../src/ChatMessage.tsx", import.meta.url), "utf8");
const messageTimeStyle = await readFile(new URL("../src/message-time.css", import.meta.url), "utf8");
const syncSource = await readFile(new URL("../src/useChatSessionSync.ts", import.meta.url), "utf8");

test("待回复状态会明确告知拾光正在回答", () => {
  assert.match(replySource, /role="status"/);
  assert.match(replySource, /拾光正在回答/);
  assert.match(replySource, /response-spinner/);
});

test("回复内容会逐字显现，并带有流式光标", () => {
  assert.match(replySource, /setInterval/);
  assert.match(replySource, /content\.slice\(0, displayedLength\)/);
  assert.match(replySource, /streaming-cursor/);
});

test("每次发送都会立即预留助手回复位置", () => {
  assert.match(appSource, /const optimisticAssistant: Message = \{/);
  assert.doesNotMatch(appSource, /const optimisticAssistant: Message \| null = streamCLI \?/);
  assert.match(appSource, /<ChatMessage/);
});

test("说话方名称和简短时间显示在同一行，且不拼进回复正文", () => {
  const speaker = chatMessageSource.indexOf('<div className="message-label">');
  const timestamp = chatMessageSource.indexOf('<time className="message-time"', speaker);
  const content = chatMessageSource.indexOf("<AssistantReply", timestamp);

  assert.ok(speaker >= 0, "聊天消息应显示说话方名称");
  assert.ok(timestamp > speaker, "说话方名称应显示在时间前面");
  assert.ok(content > timestamp, "回复正文应位于名称和时间之后");
  assert.match(chatMessageSource, /formatMessageTime\(message\.source_timestamp \|\| message\.created_at\)/);
  assert.match(chatMessageSource, /date\.getMonth\(\) \+ 1/);
  assert.match(chatMessageSource, /date\.getDate\(\)/);
  assert.match(chatMessageSource, /date\.getHours\(\)/);
  assert.match(chatMessageSource, /date\.getMinutes\(\)/);
  assert.match(chatMessageSource, /pad\(date\.getMonth\(\) \+ 1\)\}\/\$\{pad\(date\.getDate\(\)\)\} \$\{pad\(date\.getHours\(\)\)\}:\$\{pad\(date\.getMinutes\(\)\)\}/);
  assert.match(messageTimeStyle, /\.message-time\s*\{[^}]*margin-left/);
  assert.doesNotMatch(messageTimeStyle, /display:\s*block/);
});

test("SSE 完成事件不会跳过正在动画的助手回复", () => {
  assert.match(appSource, /pendingAssistantReplacementRef/);
  assert.match(appSource, /setAnimatedMessageId\(optimisticAssistant\.id\)/);
  assert.match(appSource, /localId: optimisticAssistant\.id/);
});

test("正在通过 SSE 发送时，后台同步不会覆盖加载占位", () => {
  assert.match(syncSource, /if \(!active \|\| !sessionId \|\| busy \|\| status !== "processing"\) return;/);
});

test("窗口聚焦或可见性同步不会在活跃请求时替换本地助手占位", () => {
  assert.match(syncSource, /if \(!sessionId \|\| busyRef\.current\) return;/);
});

test("回复期间仍可把新输入排队，或打断当前回复后发送", () => {
  assert.match(appSource, /useChatTurnQueue/);
  assert.match(appSource, /打断并发送/);
  assert.match(appSource, /停止回复/);
  assert.match(appSource, /queuedMessages/);
  assert.doesNotMatch(appSource, /disabled=\{!draft\.trim\(\) \|\| busy\}/);
});
