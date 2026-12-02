import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { stripTypeScriptTypes } from "node:module";

const source = await readFile(new URL("../src/api.ts", import.meta.url), "utf8");
const outputText = stripTypeScriptTypes(source);
const { api } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

test("旧后台把 API 回退到 HTML 时，明确报错而不是返回伪造的空数据", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response("<!doctype html><div id='root'></div>", { headers: { "Content-Type": "text/html" } }));
  await assert.rejects(api("/api/sessions/test/materials"), /前后端版本可能不一致/);
});

test("损坏的 JSON 不能被吞成空对象", async (t) => {
  t.mock.method(globalThis, "fetch", async () => new Response("{", { headers: { "Content-Type": "application/json" } }));
  await assert.rejects(api("/api/settings"), /响应不是有效的 JSON/);
});

test("合法数据和服务端错误仍按现有接口返回", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ items: [] }));
  assert.deepEqual(await api("/api/sessions/test/materials"), { items: [] });
  fetch.mock.mockImplementation(async () => Response.json({ detail: "对话不存在" }, { status: 404 }));
  await assert.rejects(api("/api/sessions/missing/materials"), /对话不存在/);
});
