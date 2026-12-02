import { useEffect, useRef, useState, type FormEvent } from "react";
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

export function SessionList({
  sessions, sessionId, page, creating, busySessionId, onCreate, onSelect, onRename, onDelete,
}: SessionListProps) {
  const [menuId, setMenuId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [title, setTitle] = useState("");
  const [saving, setSaving] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (editingId) inputRef.current?.focus();
  }, [editingId]);

  function startRename(session: Session) {
    setMenuId(null);
    setTitle(session.title);
    setEditingId(session.id);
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
            onBlur={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setMenuId(null);
            }}
          >
            <div className="session-row-main">
              <button
                className={`session-item ${sessionId === item.id && page === "chat" ? "selected" : ""}`}
                title={item.title}
                onClick={() => { setMenuId(null); onSelect(item.id); }}
              >
                <span className="session-dot" />{item.title}
                {item.origin === "continued" && <small className="session-origin">续聊</small>}
              </button>
              {item.origin !== "continued" && (
                <button
                  className="session-more"
                  aria-label={`管理会话 ${item.title}`}
                  aria-haspopup="menu"
                  aria-expanded={menuId === item.id}
                  onClick={(event) => {
                    event.stopPropagation();
                    setMenuId(menuId === item.id ? null : item.id);
                  }}
                >⋯</button>
              )}
            </div>
            {menuId === item.id && (
              <div className="session-menu" role="menu">
                <button role="menuitem" onClick={() => startRename(item)}>重命名</button>
                <button
                  role="menuitem"
                  className="danger"
                  disabled={busySessionId === item.id}
                  title={busySessionId === item.id ? "回复生成中，请先停止" : undefined}
                  onClick={() => { setMenuId(null); void onDelete(item); }}
                >删除</button>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
