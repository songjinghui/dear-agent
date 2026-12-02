import { expect, test } from "@playwright/test";

test("新前端和旧后台混用时，材料接口缺失不会让整个聊天页空白", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const oldBackend = (route: import("@playwright/test").Route) => route.fulfill({ status: 200, contentType: "text/html", body: "<!doctype html><div id='root'></div>" });
  await page.route("**/api/sessions/*/materials", oldBackend);
  await page.route("**/api/materials/transcription-settings", oldBackend);
  await page.goto("/");
  await page.getByText("外部材料", { exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("前后端版本可能不一致");
  await expect(page.getByRole("heading", { name: "今天，想从哪里聊起？" })).toBeVisible();
  await expect(page.getByPlaceholder("写下你此刻想说的话…")).toBeEditable();
  expect(errors).toEqual([]);
});
