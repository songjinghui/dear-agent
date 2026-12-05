import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import test from "node:test";

async function loadGroups() {
  const source = fileURLToPath(new URL("../src/memoryTopicGrouping.ts", import.meta.url));
  const compiler = fileURLToPath(new URL("../node_modules/typescript/bin/tsc", import.meta.url));
  const outputDir = await mkdtemp(join(tmpdir(), "diary-assistant-memory-topics-"));
  try {
    execFileSync(process.execPath, [compiler, "--ignoreConfig", source, "--target", "ES2022", "--module", "ESNext", "--moduleResolution", "Bundler", "--outDir", outputDir, "--skipLibCheck"], { stdio: "pipe" });
    return await import(pathToFileURL(join(outputDir, "memoryTopicGrouping.js")).href);
  } finally {
    await rm(outputDir, { recursive: true, force: true });
  }
}

test("已保存记忆按主题分组并遵循主题顺序", async () => {
  const { groupMemoriesByTopic } = await loadGroups();
  const memories = [
    { id: "friend-1", topic_id: "friendship" },
    { id: "emotion-1", topic_id: "emotional-awareness" },
    { id: "friend-2", topic_id: "friendship" },
  ];
  const topics = [
    { id: "emotional-awareness", title: "情绪觉察、自我理解与个人空间" },
    { id: "friendship", title: "友谊、亲密感与孤独" },
    { id: "uncategorized", title: "待整理" },
  ];
  const groups = groupMemoriesByTopic(memories, topics);

  assert.deepEqual(groups.map((group) => [group.title, group.memories.map((item) => item.id)]), [
    ["情绪觉察、自我理解与个人空间", ["emotion-1"]],
    ["友谊、亲密感与孤独", ["friend-1", "friend-2"]],
  ]);
});

test("未知或空主题显示在待整理分组", async () => {
  const { groupMemoriesByTopic } = await loadGroups();
  const groups = groupMemoriesByTopic([
    { id: "empty", topic_id: "" },
    { id: "future", topic_id: "later-topic" },
  ], [{ id: "uncategorized", title: "待整理" }]);

  assert.deepEqual(groups.map((group) => [group.title, group.memories.map((item) => item.id)]), [
    ["待整理", ["empty", "future"]],
  ]);
});

test("已保存记忆的主题调整走本地归属接口，而不是记忆投影写入", async () => {
  const source = await readFile(new URL("../src/preferenceActions.ts", import.meta.url), "utf8");

  assert.match(source, /const \{ topic_id, \.\.\.memoryPayload \} = payload/);
  assert.match(source, /if \(factChanged\) await api\(`\/api\/memories\/\$\{editingMemory\.id\}`/);
  assert.match(source, /\/api\/memories\/\$\{editingMemory\.id\}\/topic/);
});

test("同一显示组中的记忆呈现在一张卡片，只有同类型不会触发合并", async () => {
  const { groupMemoriesForDisplay } = await loadGroups();
  const memories = [
    { id: "preference-1", display_group_id: "shared", content: "喜欢安静的咖啡馆" },
    { id: "preference-2", display_group_id: "shared", content: "偏好安静的咖啡馆" },
    { id: "preference-3", display_group_id: "separate", content: "喜欢深入的交流" },
    { id: "experience-1", content: "在老城旅行时迷路" },
  ];

  assert.deepEqual(groupMemoriesForDisplay(memories).map((group) => group.map((item) => item.id)), [
    ["preference-1", "preference-2"], ["preference-3"], ["experience-1"],
  ]);
});

test("主题卡片保留合并组中每条原始记忆各自的编辑和删除入口", async () => {
  const component = await readFile(new URL("../src/MemoryTopicGroups.tsx", import.meta.url), "utf8");

  assert.match(component, /groupMemoriesForDisplay\(group\.memories\)/);
  assert.match(component, /onEdit\(item\)/);
  assert.match(component, /onDelete\(item\)/);
});

test("导入记忆的来源按钮紧挨对应记忆，并传递完整来源键", async () => {
  const component = await readFile(new URL("../src/MemoryTopicGroups.tsx", import.meta.url), "utf8");

  assert.match(component, /onOpenSource: \(reference: MemorySourceReference\) => void/);
  assert.match(component, /memory-source-link/);
  assert.match(component, /onClick=\{\(\) => onOpenSource\(ref\)\}/);
  assert.match(component, /from "\.\/memorySourceRefs"/);
  assert.match(component, /disabled=\{ref\.source_deleted\}/);
});
