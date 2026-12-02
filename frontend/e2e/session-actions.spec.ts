import { expect, test } from "@playwright/test";

test("原生会话可以重命名和删除", async ({ page }) => {
  await page.goto("/");
  const row = page.locator(".session-row").first();
  await expect(row).toBeVisible();

  await row.hover();
  await row.getByRole("button", { name: /管理会话/ }).click();
  await page.getByRole("menuitem", { name: "重命名" }).click();
  await page.getByLabel("会话名称").fill("重命名后的会话");
  await page.getByRole("button", { name: "保存" }).click();
  await expect(page.getByTitle("重命名后的会话")).toBeVisible();

  page.once("dialog", (dialog) => dialog.accept());
  const renamedRow = page.locator(".session-row", { hasText: "重命名后的会话" });
  await renamedRow.hover();
  await renamedRow.getByRole("button", { name: /管理会话/ }).click();
  await page.getByRole("menuitem", { name: "删除" }).click();
  await expect(page.getByTitle("重命名后的会话")).toHaveCount(0);
});
