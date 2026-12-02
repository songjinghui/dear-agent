import { expect, test } from "@playwright/test";

test("失败的最后一轮可以重试并补上助手回复", async ({ page }) => {
  await page.route("**/api/chat", async (route) => {
    const payload = route.request().postDataJSON() as { retry?: boolean };
    if (!payload.retry) {
      await route.fulfill({
        status: 502,
        contentType: "application/json",
        body: JSON.stringify({ detail: "模拟模型失败" }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        user_message: { id: "retry-user", role: "user", content: "请回答", created_at: new Date().toISOString() },
        assistant_message: {
          id: "retry-assistant", role: "assistant", content: "重试后的回答",
          created_at: new Date().toISOString(), speaker: "assistant",
        },
        memory_suggestions: [],
      }),
    });
  });

  await page.goto("/");
  await page.getByPlaceholder("写下你此刻想说的话…").fill("请回答");
  await page.getByRole("button", { name: "发送" }).click();

  await expect(page.getByText("上一条消息还没有收到回复。")).toBeVisible();
  await page.getByRole("button", { name: "重试" }).click();

  await expect(page.getByText("重试后的回答")).toBeVisible();
  await expect(page.getByText("上一条消息还没有收到回复。")).toHaveCount(0);
});
