import { expect, test } from "@playwright/test";

test("会话管理操作以弹出菜单展示，不挤占会话列表", async ({ page }) => {
  await page.goto("/");
  const row = page.locator(".session-row").first();
  await expect(row).toBeVisible();
  const heightBeforeOpeningMenu = await row.evaluate((element) => element.getBoundingClientRect().height);
  const trigger = row.getByRole("button", { name: /管理会话/ });

  await row.hover();
  const triggerBounds = await trigger.boundingBox();
  await trigger.click();
  const menu = page.getByRole("menu");
  await expect(menu).toBeVisible();
  const menuBounds = await menu.boundingBox();

  await expect.poll(() => row.evaluate((element) => element.getBoundingClientRect().height)).toBe(heightBeforeOpeningMenu);
  expect(menuBounds?.x).toBeGreaterThanOrEqual((triggerBounds?.x ?? 0) + (triggerBounds?.width ?? 0));
});

test("滚动到列表末尾后，会话管理菜单仍完整可操作", async ({ page }) => {
  const sessions = Array.from({ length: 30 }, (_, index) => ({
    id: `session-${index}`,
    title: `测试会话 ${index + 1}`,
    created_at: "2026-01-01T00:00:00+00:00",
    updated_at: "2026-01-01T00:00:00+00:00",
    mode: "chat",
    origin: "native",
  }));
  let deleteRequested = false;
  await page.route("**/api/sessions", async (route) => {
    if (route.request().method() === "GET") await route.fulfill({ json: sessions });
    else await route.continue();
  });
  await page.route("**/api/sessions/session-29", async (route) => {
    if (route.request().method() === "DELETE") {
      deleteRequested = true;
      await route.fulfill({ json: { deleted: true } });
    } else await route.continue();
  });
  await page.route("**/api/sessions/*/messages", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/sessions/*/chat-status", (route) => route.fulfill({ json: { status: "idle", error: null } }));

  await page.goto("/");
  const list = page.locator(".session-list");
  await list.evaluate((element) => { element.scrollTop = element.scrollHeight; });
  const row = page.locator(".session-row").last();
  await row.hover();
  await row.getByRole("button", { name: /管理会话/ }).click();
  const menu = page.getByRole("menu");
  await expect(menu).toBeVisible();
  const deleteAction = page.getByRole("menuitem", { name: "删除" });

  await expect.poll(() => deleteAction.evaluate((element) => {
    const bounds = element.getBoundingClientRect();
    const hitTarget = document.elementFromPoint(bounds.left + bounds.width / 2, bounds.top + bounds.height / 2);
    return hitTarget === element || element.contains(hitTarget);
  })).toBe(true);
  page.once("dialog", (dialog) => dialog.accept());
  await deleteAction.click();
  await expect.poll(() => deleteRequested).toBe(true);
  await expect(page.getByTitle("测试会话 30")).toHaveCount(0);
});

test("键盘打开会话管理菜单后可访问各项操作", async ({ page }) => {
  await page.goto("/");
  const row = page.locator(".session-row").first();
  const trigger = row.getByRole("button", { name: /管理会话/ });
  await trigger.focus();
  await page.keyboard.press("Enter");

  const rename = page.getByRole("menuitem", { name: "重命名" });
  await expect(rename).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(page.getByRole("menuitem", { name: "删除" })).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Enter");
  await expect(page.getByLabel("会话名称")).toBeFocused();
});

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
