import { expect, test } from "@playwright/test";

test("聊天链接默认显式读取、可关闭，并在回复后刷新资料卡", async ({ page }, testInfo) => {
  await page.goto("/");
  await expect(page.getByText("外部材料", { exact: true })).toBeVisible();
  await page.route("**/api/chat/memory-preview", (route) => route.fulfill({ json: { memories: [] } }));
  const requests: { read_links: boolean; session_id: string }[] = [];
  await page.route("**/api/chat", async (route) => {
    const input = route.request().postDataJSON();
    requests.push(input);
    if (input.read_links) {
      await page.request.post(`/api/sessions/${input.session_id}/materials/upload?filename=chat-link.txt`, { data: "从链接读到的内容", headers: { "Content-Type": "application/octet-stream" } });
    }
    await route.fulfill({ json: { user_message: { id: crypto.randomUUID(), role: "user", content: input.content }, assistant_message: { id: crypto.randomUUID(), role: "assistant", content: "依据读取结果回答" }, memory_suggestions: [] } });
  });
  await page.locator(".composer textarea").fill("总结 https://example.com/a");
  const checkbox = page.getByRole("checkbox", { name: /读取消息中的公开链接/ });
  await expect(checkbox).toBeChecked();
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath("chat-link-option-mobile.png"), fullPage: true });
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0].read_links).toBe(true);
  await page.getByText("外部材料", { exact: true }).click();
  await expect(page.getByRole("article", { name: "chat-link.txt" })).toBeVisible();
  await page.locator(".composer textarea").fill("不用读取 https://example.com/b");
  await checkbox.uncheck();
  await page.getByRole("button", { name: "发送", exact: true }).click();
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1].read_links).toBe(false);
});
