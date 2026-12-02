import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";

const source = await readFile(new URL("../src/chatStream.ts", import.meta.url), "utf8");
const { consumeChatStream } = await import(`data:text/javascript;base64,${Buffer.from(stripTypeScriptTypes(source)).toString("base64")}`);
const response = (chunks) => new Response(new ReadableStream({ start(controller) {
  for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk));
  controller.close();
} }));

test("SSE 可跨网络块解析，完成事件仍交给动画层", async () => {
  const deltas = [], complete = [];
  const done = { type: "done", user_message: { id: "u" }, assistant_message: { id: "a" } };
  await consumeChatStream(response(['data: {"type":"delta",', '"content":"你好"}\n\n', `data: ${JSON.stringify(done)}`]), {
    onDelta: (text) => deltas.push(text), onDone: (turn) => complete.push(turn),
  });
  assert.deepEqual(deltas, ["你好"]);
  assert.equal(complete[0].assistant_message.id, "a");
});
test("SSE 未完成不能当成成功", async () => {
  await assert.rejects(consumeChatStream(response([]), { onDelta() {}, onDone() {} }), /提前结束/);
});
test("SSE 错误保留服务端原因", async () => {
  await assert.rejects(consumeChatStream(response(['data: {"type":"error","message":"服务失败"}\n\n']), { onDelta() {}, onDone() {} }), /服务失败/);
});
test("SSE 中断保持 AbortError 语义", async () => {
  await assert.rejects(consumeChatStream(response(['data: {"type":"interrupted"}\n\n']), { onDelta() {}, onDone() {} }), { name: "AbortError" });
});
