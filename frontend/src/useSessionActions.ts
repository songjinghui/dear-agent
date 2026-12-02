import { useRef, useState, type Dispatch, type SetStateAction } from "react";
import { api } from "./api";
import type { MemorySuggestion, Message, Page, Session } from "./types";

type SessionActionsOptions = {
  sessions: Session[];
  sessionId: string;
  page: Page;
  navigate: (page: Page) => void;
  refreshActiveSession: () => Promise<void>;
  setSessions: Dispatch<SetStateAction<Session[]>>;
  setSessionId: Dispatch<SetStateAction<string>>;
  setMessages: Dispatch<SetStateAction<Message[]>>;
  setMemorySuggestions: Dispatch<SetStateAction<MemorySuggestion[]>>;
  setError: Dispatch<SetStateAction<string>>;
  setNotice: Dispatch<SetStateAction<string>>;
};

export function useSessionActions({
  sessions, sessionId, page, navigate, refreshActiveSession, setSessions, setSessionId,
  setMessages, setMemorySuggestions, setError, setNotice,
}: SessionActionsOptions) {
  const [sessionCreationPending, setSessionCreationPending] = useState(false);
  const creatingSessionRef = useRef(false);

  async function newSession() {
    if (creatingSessionRef.current) return;
    creatingSessionRef.current = true;
    setSessionCreationPending(true);
    try {
      const item = await api<Session>("/api/sessions", { method: "POST", body: JSON.stringify({ title: "新的对话" }) });
      setSessions((current) => [item, ...current.filter((session) => session.id !== item.id)]);
      setSessionId(item.id);
      setMessages([]);
      navigate("chat");
    } catch (e) { setError((e as Error).message); }
    finally { creatingSessionRef.current = false; setSessionCreationPending(false); }
  }

  function selectSession(id: string) {
    setSessionId(id);
    navigate("chat");
    if (sessionId === id && page === "chat") void refreshActiveSession().catch((e) => setError((e as Error).message));
  }

  async function changeSessionMode(mode: Session["mode"]) {
    if (!sessionId || mode === sessions.find((session) => session.id === sessionId)?.mode) return;
    try {
      const updated = await api<Session>(`/api/sessions/${encodeURIComponent(sessionId)}/mode`, {
        method: "PATCH", body: JSON.stringify({ mode }),
      });
      setSessions((current) => current.map((session) => session.id === updated.id
        ? { ...session, mode: updated.mode, updated_at: updated.updated_at }
        : session));
      setError("");
    } catch (e) { setError((e as Error).message); }
  }

  async function renameSession(id: string, title: string) {
    try {
      const updated = await api<Session>(`/api/sessions/${encodeURIComponent(id)}/title`, {
        method: "PATCH", body: JSON.stringify({ title }),
      });
      setSessions((current) => current.map((session) => session.id === updated.id
        ? { ...session, title: updated.title, updated_at: updated.updated_at }
        : session));
      setError("");
      setNotice("会话名称已更新");
      window.setTimeout(() => setNotice(""), 2800);
    } catch (e) {
      setError((e as Error).message);
      throw e;
    }
  }

  async function deleteSession(item: Session) {
    if (!window.confirm(`删除会话《${item.title}》？会话消息、摘要、记忆候选和模型调用记录会一并删除；已确认的长期记忆会保留。`)) return;
    try {
      await api(`/api/sessions/${encodeURIComponent(item.id)}`, { method: "DELETE" });
      const remaining = sessions.filter((session) => session.id !== item.id);
      setSessions(remaining);
      setMemorySuggestions((current) => current.filter((suggestion) => suggestion.session_id !== item.id));
      if (sessionId === item.id) {
        setMessages([]);
        if (remaining[0]) { setSessionId(remaining[0].id); navigate("chat"); }
        else { await newSession(); }
      }
      setNotice("会话已删除");
      window.setTimeout(() => setNotice(""), 2800);
    } catch (e) { setError((e as Error).message); }
  }

  return { sessionCreationPending, newSession, selectSession, changeSessionMode, renameSession, deleteSession };
}
