import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent } from "react";
import { createPortal } from "react-dom";
import type { Page, Session } from "./types";
import "./SessionList.css";

type SessionListProps = {
  sessions: Session[];
  sessionId: string;
  page: Page;
  creating: boolean;
  busySessionId?: string;
  onCreate: () => void;
  onSelect: (sessionId: string) => void;
  onRename: (sessionId: string, title: string) => Promise<void>;
  onDelete: (session: Session) => Promise<void>;
};

const SESSION_MENU_WIDTH = 112;
const SESSION_MENU_HEIGHT = 74;
const VIEWPORT_GUTTER = 8;

export function SessionList({
  sessions, sessionId, page, creating, busySessionId, onCreate, onSelect, onRename, onDelete,
}: SessionListProps) {
  const [menuId, setMenuId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [saving, setSaving] = useState(false);
  const [menuPosition, setMenuPosition] = useState<{ top: number; left: number } | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuFirstItemRef = useRef<HTMLButtonElement>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (editingId) inputRef.current?.focus();
  }, [editingId]);

  function closeMenu(restoreTriggerFocus = false) {
    const trigger = menuTriggerRef.current;
    setMenuId(null);
    setMenuPosition(null);
    menuTriggerRef.current = null;
    if (restoreTriggerFocus) requestAnimationFrame(() => trigger?.focus());
  }

  useEffect(() => {
    if (!menuId) return;
    const containsMenuTarget = (target: EventTarget | null) => target instanceof Node && (
      menuRef.current?.contains(target) || menuTriggerRef.current?.contains(target)
    );
    const closeOnOutsidePress = (event: PointerEvent) => {
      if (!containsMenuTarget(event.target)) closeMenu();
    };
    const closeOnFocusChange = (event: FocusEvent) => {
      if (!containsMenuTarget(event.target)) closeMenu();
    };
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeMenu(true);
    };
    const closeOnScroll = () => closeMenu();
    document.addEventListener("pointerdown", closeOnOutsidePress);
    document.addEventListener("focusin", closeOnFocusChange);
    document.addEventListener("keydown", closeOnEscape);
    window.addEventListener("scroll", closeOnScroll, true);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsidePress);
      document.removeEventListener("focusin", closeOnFocusChange);
      document.removeEventListener("keydown", closeOnEscape);
      window.removeEventListener("scroll", closeOnScroll, true);
    };
  }, [menuId]);

  useEffect(() => {
    if (menuId && menuPosition) menuFirstItemRef.current?.focus();
  }, [menuId, menuPosition]);

  function startRename(session: Session) {
    closeMenu();
    setTitle(session.title);
    setEditingId(session.id);
  }

  function toggleMenu(event: MouseEvent<HTMLButtonElement>, sessionId: string) {
    event.stopPropagation();
    if (menuId === sessionId) {
      closeMenu();
      return;
    }
    const triggerBounds = event.currentTarget.getBoundingClientRect();
    const opensAbove = triggerBounds.bottom + SESSION_MENU_HEIGHT + VIEWPORT_GUTTER > window.innerHeight;
    const opensRight = triggerBounds.right + SESSION_MENU_WIDTH + VIEWPORT_GUTTER <= window.innerWidth;
    menuTriggerRef.current = event.currentTarget;
    setMenuId(sessionId);
    setMenuPosition({
      top: opensAbove ? Math.max(VIEWPORT_GUTTER, triggerBounds.top - SESSION_MENU_HEIGHT - 4) : triggerBounds.bottom + 4,
      left: opensRight ? triggerBounds.right + 4 : Math.max(VIEWPORT_GUTTER, triggerBounds.left - SESSION_MENU_WIDTH - 4),
    });
  }

  function handleMenuKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? []);
    if (!items.length) return;
    const activeIndex = items.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const offset = event.key === "ArrowDown" ? 1 : -1;
      items[(activeIndex + offset + items.length) % items.length]?.focus();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      items[event.key === "Home" ? 0 : items.length - 1]?.focus();
    }
  }

  async function submitRename(event: FormEvent<HTMLFormElement>, sessionIdToRename: string) {
    event.preventDefault();
    const nextTitle = title.trim();
    if (!nextTitle) return;
    setSaving(true);
    try {
      await onRename(sessionIdToRename, nextTitle);
      setEditingId(null);
    } catch {
      // App owns the visible error message; keep the editor open for another try.
    } finally {
      setSaving(false);
    }
  }

  const menuSession = menuId ? sessions.find((session) => session.id === menuId) : null;

  return (
    <div className="session-section">
      <div className="section-heading">
        <span>最近对话</span>
        <button aria-label="新建对话" title="新建对话" onClick={onCreate} disabled={creating}>＋</button>
      </div>
      <div className="session-list">
        {sessions.map((item) => editingId === item.id ? (
          <form className="session-rename" key={item.id} onSubmit={(event) => void submitRename(event, item.id)}>
            <input
              ref={inputRef}
              aria-label="会话名称"
              maxLength={80}
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Escape") setEditingId(null); }}
            />
            <div className="session-rename-actions">
              <button type="button" onClick={() => setEditingId(null)}>取消</button>
              <button className="primary" type="submit" disabled={saving || !title.trim()}>
                {saving ? "保存中" : "保存"}
              </button>
            </div>
          </form>
        ) : (
          <div
            className={`session-row ${menuId === item.id ? "menu-open" : ""}`}
            key={item.id}
          >
            <div className="session-row-main">
              <button
                className={`session-item ${sessionId === item.id && page === "chat" ? "selected" : ""}`}
                title={item.title}
                onClick={() => { closeMenu(); onSelect(item.id); }}
              >
                <span className="session-dot" />{item.title}
                {item.origin === "continued" && <small className="session-origin">续聊</small>}
                {item.origin === "imported" && <small className="session-origin">导入</small>}
              </button>
              {item.origin === "native" && (
                <button
                  className="session-more"
                  aria-label={`管理会话 ${item.title}`}
                  aria-haspopup="menu"
                  aria-expanded={menuId === item.id}
                  onClick={(event) => toggleMenu(event, item.id)}
                >⋯</button>
              )}
            </div>
          </div>
        ))}
      </div>
      {menuSession && menuPosition && createPortal(
        <div className="session-menu" ref={menuRef} role="menu" style={menuPosition} onKeyDown={handleMenuKeyDown}>
          <button ref={menuFirstItemRef} role="menuitem" onClick={() => startRename(menuSession)}>重命名</button>
          <button
            role="menuitem"
            className="danger"
            disabled={busySessionId === menuSession.id}
            title={busySessionId === menuSession.id ? "回复生成中，请先停止" : undefined}
            onClick={() => { closeMenu(); void onDelete(menuSession); }}
          >删除</button>
        </div>,
        document.body,
      )}
    </div>
  );
}
