import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const app = await readFile(new URL("../src/App.tsx", import.meta.url), "utf8");
const queue = await readFile(new URL("../src/useChatTurnQueue.ts", import.meta.url), "utf8");

test("聊天页不再提供外部材料入口和链接读取选项", () => {
  assert.doesNotMatch(app, /ExternalMaterials|ChatLinkOption|read_links|\/materials/);
  assert.doesNotMatch(queue, /readLinks/);
});
