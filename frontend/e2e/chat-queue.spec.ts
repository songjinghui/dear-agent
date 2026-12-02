import { expect, test } from "@playwright/test";

test("回复进行时可连续排队，并能打断当前回复后继续发送", async ({ page }) => {
  let releaseFirst: (() => void) | undefined;
  const firstAborted = new Promise<void>((resolve) => { releaseFirst = resolve; });
  let firstStarted: (() => void) | undefined;
  const firstRequest = new Promise<void>((resolve) => { firstStarted = resolve; });
  const sent: string[] = [];
  let interrupted = 0;

  await page.route("**/api/chat/memory-preview", (route) => route.fulfill({ json: { memories: [] } }));
  await page.route("**/api/sessions/*/interrupt", async (route) => {
    interrupted++;
    releaseFirst?.();
    await route.fulfill({ json: { interrupted: true } });
  });
  await page.route("**/api/chat", async (route) => {
    const content = route.request().postDataJSON().content as string;
    sent.push(content);
    if (content === "第一条") {
      firstStarted?.();
      await firstAborted;
      await route.abort();
      return;
    }
    await route.fulfill({ json: {
      user_message: { id: `user-${content}`, role: "user", content, created_at: new Date().toISOString() },
      assistant_message: { id: `assistant-${content}`, role: "assistant", content: `收到${content}`, created_at: new Date().toISOString() },
      memory_suggestions: [],
    } });
  });

  await page.goto("/");
  await expect(page.locator(".session-item.selected")).toBeVisible();
  const composer = page.locator(".composer textarea");
  await composer.fill("第一条");
  await page.getByRole("button", { name: "发送" }).click();
  await firstRequest;
  await composer.fill("第二条");
  await page.getByRole("button", { name: "加入发送队列" }).click();
  await expect(page.locator(".chat-queue-status")).toContainText("已排队 1 条");
  expect(sent).toEqual(["第一条"]);

  await composer.fill("第三条");
  await page.getByRole("button", { name: "打断并发送" }).click();

  await expect.poll(() => sent).toEqual(["第一条", "第二条", "第三条"]);
  expect(interrupted).toBe(1);
  await expect(page.getByText("收到第三条")).toBeVisible();
});
