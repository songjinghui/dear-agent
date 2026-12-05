import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { resolveArchiveSourceLocation } from "./archiveSourceLocation";
import { loadMemorySourceConversation, loadNativeSourceConversation } from "./memorySourceLoader";
import type { ArchivePage, MemorySourceReference, Message, Page, Session } from "./types";

export function useMemorySourceNavigation({
  page,
  sessions,
  messages,
  navigate,
  openSession,
  setError,
}: {
  page: Page;
  sessions: Session[];
  messages: Message[];
  navigate: (page: Page) => void;
  /** 打开日常对话会话；消息由聊天同步负责载入。 */
  openSession: (sessionId: string) => void;
  setError: (message: string) => void;
}) {
  const [sourceConversation, setSourceConversation] = useState<ArchivePage | null>(null);
  const [targetMessageId, setTargetMessageId] = useState<string | null>(null);
  const [nativeTarget, setNativeTarget] = useState<{ sessionId: string; messageId: string } | null>(null);
  const scrolledNativeMessage = useRef<string | null>(null);
  const visibleSessions = useMemo(() => sourceConversation ? [
    { id: sourceConversation.session.id, title: sourceConversation.session.title, updated_at: sourceConversation.session.updated_at, mode: "chat" as const, origin: "imported" as const },
    ...sessions.filter((session) => session.id !== sourceConversation.session.id),
  ] : sessions, [sourceConversation, sessions]);

  useEffect(() => {
    if (page !== "chat" || !sourceConversation || !targetMessageId) return;
    document.getElementById(`chat-message-${targetMessageId}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [page, sourceConversation?.session.id, sourceConversation?.offset, targetMessageId]);

  useEffect(() => {
    if (page !== "chat" || !nativeTarget) return;
    if (scrolledNativeMessage.current === nativeTarget.messageId
      || !messages.some((message) => message.id === nativeTarget.messageId)) return;
    // 日常对话的消息由聊天同步稍后载入；下一帧再定位，以覆盖聊天页默认的“滚动到最新消息”。
    const frame = requestAnimationFrame(() => {
      scrolledNativeMessage.current = nativeTarget.messageId;
      document.getElementById(`chat-message-${nativeTarget.messageId}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
    return () => cancelAnimationFrame(frame);
  }, [page, messages, nativeTarget]);

  useEffect(() => {
    if (page !== "chat") setNativeTarget(null);
  }, [page]);

  const clearSource = useCallback(() => {
    setSourceConversation(null);
    setTargetMessageId(null);
    setNativeTarget(null);
  }, []);

  const openSource = useCallback(async (source: MemorySourceReference) => {
    try {
      if (typeof source.archive_id === "string") {
        const loaded = await loadMemorySourceConversation({ ...source, archive_id: source.archive_id }, resolveArchiveSourceLocation, api);
        setSourceConversation(loaded.conversation);
        setTargetMessageId(loaded.targetMessageId);
      } else {
        clearSource();
        const target = await loadNativeSourceConversation(source, api);
        setNativeTarget(target);
        openSession(target.sessionId);
      }
      setError("");
      navigate("chat");
    } catch (cause) {
      setError((cause as Error).message);
    }
  }, [clearSource, navigate, openSession, setError]);

  return {
    sourceConversation,
    targetMessageId: nativeTarget?.messageId ?? targetMessageId,
    openSource,
    clearSource,
    visibleSessions,
  };
}
