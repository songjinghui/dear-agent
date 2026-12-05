import { expect, test } from "@playwright/test";

test("聊天首页可用，侧栏切换会写入路由且刷新后保留", async ({ page }) => {
  await page.goto("/");

  await expect(page.getByRole("heading", { name: "今天，想从哪里聊起？" })).toBeVisible();
  await expect(page.getByPlaceholder("写下你此刻想说的话…")).toBeVisible();

  await page.getByRole("button", { name: /记忆/ }).click();
  await expect(page).toHaveURL(/\/memories$/);
  await expect(page.getByRole("heading", { name: "我的记忆" })).toBeVisible();

  await page.reload();
  await expect(page).toHaveURL(/\/memories$/);
  await expect(page.getByRole("heading", { name: "我的记忆" })).toBeVisible();
});

test("从记忆跳到来源会话再返回时恢复记忆列表位置", async ({ page }) => {
  const source = {
    archive_id: "archive-source",
    session_id: "imported-source-session",
    message_id: "source-message",
    sequence: 7,
    timestamp: "2026-01-01T00:00:00Z",
    session_title: "来源会话",
  };
  const memories = Array.from({ length: 18 }, (_, index) => ({
    id: `memory-${index}`,
    content: `用于滚动恢复验证的记忆条目 ${index + 1}。内容足够长，确保卡片和列表具有稳定的页面高度。`,
    topic_id: "uncategorized",
    memory_type: "semantic",
    importance: 3,
    sensitivity: "normal",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    source: index === 10 ? "导入档案审核采纳" : undefined,
    source_refs: index === 10 ? JSON.stringify([source]) : "[]",
  }));
  await page.route("**/api/memories**", (route) => route.fulfill({ json: memories }));
  await page.route("**/api/memory-topics", (route) => route.fulfill({ json: [{ id: "uncategorized", title: "未分类", summary: "", status: "active", sort_order: 0, memory_count: memories.length }] }));
  await page.route("**/api/archives/archive-source/sessions/imported-source-session/messages/source-message", (route) => route.fulfill({
    json: { archive_id: source.archive_id, session_id: source.session_id, id: source.message_id, page_offset: 0 },
  }));
  await page.route("**/api/archives/sessions/imported-source-session/messages?*", (route) => route.fulfill({
    json: {
      session: {
        id: source.session_id,
        title: source.session_title,
        source_platform: "test",
        import_id: source.archive_id,
        origin: "imported",
        continuable: false,
        created_at: source.timestamp,
        updated_at: source.timestamp,
        message_count: 1,
      },
      items: [{ id: source.message_id, role: "user", content: "这是记忆对应的原始消息。", created_at: source.timestamp, sequence: source.sequence, source_message_id: "original-source-message", origin: "imported" }],
      summaries: [],
      total: 1,
      limit: 100,
      offset: 0,
    },
  }));

  await page.goto("/memories");
  await expect(page.getByRole("heading", { name: "我的记忆" })).toBeVisible();
  const sourceLink = page.getByRole("button", { name: "打开《来源会话》并定位原消息" });
  await sourceLink.scrollIntoViewIfNeeded();
  const memoryScrollY = await page.evaluate(() => window.scrollY);
  expect(memoryScrollY).toBeGreaterThan(0);
  await sourceLink.click();

  await expect(page.getByRole("heading", { name: "来源会话" })).toBeVisible();
  await expect(page.locator("#chat-message-source-message")).toHaveAttribute("aria-current", "location");
  await page.getByRole("button", { name: "返回记忆" }).click();
  await expect(page.getByRole("heading", { name: "我的记忆" })).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBeCloseTo(memoryScrollY, 0);
});

test("来自日常对话的记忆来源打开该会话并高亮原消息", async ({ page }) => {
  const source = { kind: "conversation", session_id: "native-source-session", message_id: "native-source-message", quote: "我不喝咖啡" };
  const timestamp = "2026-01-01T00:00:00Z";
  const messages = [
    ...Array.from({ length: 30 }, (_, index) => ({ id: `earlier-${index}`, role: "user", content: `之前的第 ${index + 1} 条消息`, created_at: timestamp, sequence: index + 1, origin: "native" })),
    { id: source.message_id, role: "user", content: "这是记忆对应的原话。", created_at: timestamp, sequence: 31, origin: "native" },
    { id: "native-reply", role: "assistant", content: "记住了。", created_at: timestamp, sequence: 32, origin: "native" },
  ];
  await page.route("**/api/memories**", (route) => route.fulfill({ json: [{
    id: "memory-native", content: "用户不喝咖啡", topic_id: "uncategorized", memory_type: "semantic", importance: 3,
    sensitivity: "normal", created_at: timestamp, updated_at: timestamp,
    source: "日常对话记忆建议（用户确认）", source_refs: JSON.stringify([source]),
  }] }));
  await page.route("**/api/memory-topics", (route) => route.fulfill({ json: [{ id: "uncategorized", title: "未分类", summary: "", status: "active", sort_order: 0, memory_count: 1 }] }));
  await page.route("**/api/sessions", (route) => (route.request().method() === "GET"
    ? route.fulfill({ json: [{ id: source.session_id, title: "日常对话", created_at: timestamp, updated_at: timestamp, mode: "chat", origin: "native" }] })
    : route.continue()));
  await page.route("**/api/sessions/native-source-session/messages", (route) => route.fulfill({ json: messages }));
  await page.route("**/api/sessions/native-source-session/chat-status", (route) => route.fulfill({ json: { status: "idle", error: null } }));

  await page.goto("/memories");
  await page.getByRole("button", { name: "打开对话《日常对话》并定位原消息" }).click();

  await expect(page).toHaveURL(/\/$/);
  const target = page.locator("#chat-message-native-source-message");
  await expect(target).toHaveAttribute("aria-current", "location");
  await expect(target).toBeInViewport();
  await expect(page.getByPlaceholder("写下你此刻想说的话…")).toBeVisible();

  await page.getByRole("button", { name: /记忆/ }).click();
  await expect(page.getByRole("heading", { name: "我的记忆" })).toBeVisible();
  await page.goBack();
  await expect(page.getByPlaceholder("写下你此刻想说的话…")).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 0));
  expect(await target.getAttribute("aria-current")).toBeNull();
});
