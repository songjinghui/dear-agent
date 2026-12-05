import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("会话管理菜单是脱离滚动列表的页面浮层", async () => {
  const styles = await readFile(new URL("../src/SessionList.css", import.meta.url), "utf8");
  const component = await readFile(new URL("../src/SessionList.tsx", import.meta.url), "utf8");

  assert.match(styles, /\.session-menu\{[^}]*position:fixed/);
  assert.match(component, /triggerBounds\.right \+ 4/);
});

test("打开会话管理菜单后会将键盘焦点交给首个操作项", async () => {
  const component = await readFile(new URL("../src/SessionList.tsx", import.meta.url), "utf8");

  assert.match(component, /menuFirstItemRef\.current\?\.focus\(\)/);
  assert.match(component, /onKeyDown=\{handleMenuKeyDown\}/);
});
