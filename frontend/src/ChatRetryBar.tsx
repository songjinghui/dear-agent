import { useState } from "react";
import { consumeChatStream } from "./chatStream";
import type { MemorySuggestion, Message } from "./types";
import "./ChatRetryBar.css";

type ChatRetryBarProps = {
  sessionId: string;
  content: string;
  visible: boolean;
  onDone: (message: Message, suggestions: MemorySuggestion[]) => void;
  onError: (message: string) => void;
};

export function ChatRetryBar({ sessionId, content, visible, onDone, onError }: ChatRetryBarProps) {
  const [running, setRunning] = useState(false);
  const [draft, setDraft] = useState("");

  async function retry() {
    if (!sessionId || !content || running) return;
    setRunning(true);
    setDraft("");
    try {
      const response = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, content, retry: true }),
      });
      if (!response.ok) {
        const failure = await response.json().catch(() => ({}));
        throw new Error(failure.detail || `重试失败（${response.status}）`);
      }
      if (response.headers.get("content-type")?.includes("text/event-stream")) {
        await consumeChatStream(response, {
          onDelta(chunk) { setDraft((current) => current + chunk); },
          onDone(item) {
            if (item.assistant_message) onDone(item.assistant_message, item.memory_suggestions || []);
          },
        });
      } else {
        const result = await response.json() as { assistant_message: Message; memory_suggestions?: MemorySuggestion[] };
        onDone(result.assistant_message, result.memory_suggestions || []);
      }
      setDraft("");
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setRunning(false);
    }
  }

  if (!visible) return null;
  return (
    <div className="chat-retry">
      {running && draft && (
        <article className="message assistant retry-message">
          <div className="avatar">拾</div>
          <div className="message-body">
            <div className="message-label">拾光</div>
            <div className="message-text">{draft}</div>
          </div>
        </article>
      )}
      <div className="chat-retry-bar" role="status">
        <span>{running ? "正在重新生成回复…" : "上一条消息还没有收到回复。"}</span>
        <button type="button" onClick={() => void retry()} disabled={running || !content}>
          {running ? "重试中" : "重试"}
        </button>
      </div>
    </div>
  );
}
