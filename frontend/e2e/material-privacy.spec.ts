import { expect, test } from "@playwright/test";

test("聊天不再配置上下文或逐次确认记忆，链接后的追问照常发送", async ({ page }, testInfo) => {
  let previews = 0, dialogs = 0;
  const sent: Record<string, unknown>[] = [];
  page.on("dialog", async (dialog) => { dialogs++; await dialog.dismiss(); });
  await page.route("**/api/chat/memory-preview", (route) => {
    previews++;
    return route.fulfill({ json: { memories: [{ id: "secret", content: "敏感记忆", fingerprint: "old" }] } });
  });
  await page.route("**/api/chat", (route) => {
    const input = route.request().postDataJSON();
    sent.push(input);
    return route.fulfill({ json: { user_message: { id: crypto.randomUUID(), role: "user", content: input.content }, assistant_message: { id: crypto.randomUUID(), role: "assistant", content: "ok" }, memory_suggestions: [] } });
  });
  await page.goto("/");
  await expect(page.locator(".session-item.selected")).toBeVisible();
  await expect(page.getByRole("combobox", { name: "本轮上下文" })).toHaveCount(0);
  for (const text of ["总结 https://example.com/a", "刚才第二点展开说说"]) {
    await page.locator(".composer textarea").fill(text);
    await page.getByRole("button", { name: "发送", exact: true }).click();
    await expect.poll(() => sent.length).toBe(text.startsWith("总结") ? 1 : 2);
  }
  expect(previews).toBe(0);
  expect(dialogs).toBe(0);
  expect(sent.every((item) => !("context_scope" in item) && !("sensitive_approvals" in item))).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("continuous-chat.png"), fullPage: true });
});

test("记忆授权在设置保存，刷新保留，撤销生效", async ({ page }, testInfo) => {
  await page.goto("/settings");
  const normal = page.getByRole("switch", { name: "允许把相关普通长期记忆加入模型请求" });
  const sensitive = page.getByRole("switch", { name: "允许使用相关敏感记忆" });
  await expect(sensitive).toHaveAttribute("aria-checked", "false");
  await normal.click();
  await sensitive.click();
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.locator(".success-toast")).toBeVisible();
  await page.reload();
  await expect(sensitive).toHaveAttribute("aria-checked", "true");
  await sensitive.click();
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.locator(".success-toast")).toBeVisible();
  await page.reload();
  await expect(sensitive).toHaveAttribute("aria-checked", "false");
  await page.screenshot({ path: testInfo.outputPath("memory-permissions.png"), fullPage: true });
});

test("历史档案检索开关可见、保存后刷新保留并可关闭", async ({ page }) => {
  await page.goto("/settings");
  const archive = page.getByRole("switch", { name: "允许检索历史档案并附加到模型请求" });
  await expect(archive).toBeVisible();
  await expect(archive).toHaveAttribute("aria-checked", "false");
  await archive.click();
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.locator(".success-toast")).toBeVisible();
  await page.reload();
  await expect(archive).toHaveAttribute("aria-checked", "true");
  await archive.click();
  await page.getByRole("button", { name: "保存设置", exact: true }).click();
  await expect(page.locator(".success-toast")).toBeVisible();
  await page.reload();
  await expect(archive).toHaveAttribute("aria-checked", "false");
});
