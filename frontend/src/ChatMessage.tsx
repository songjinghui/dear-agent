import { AssistantReply } from "./AssistantReply";
import { ImageAttachments } from "./ImageAttachments";
import "./message-time.css";
import type { Message } from "./types";

type ChatMessageProps = {
  message: Message;
  waiting: boolean;
  streaming: boolean;
  revealing: boolean;
  highlighted?: boolean;
  onRevealComplete: () => void;
};

function formatMessageTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function ChatMessage({
  message,
  waiting,
  streaming,
  revealing,
  highlighted = false,
  onRevealComplete,
}: ChatMessageProps) {
  const speaker = message.origin === "imported"
    ? message.speaker_label || message.speaker || message.role
    : message.role === "assistant" ? "拾光" : "你";

  return (
      <article id={`chat-message-${message.id}`} className={`message ${message.role} ${highlighted ? "source-target" : ""}`} aria-current={highlighted ? "location" : undefined}>
      <div className="avatar">{message.role === "assistant" ? "拾" : "我"}</div>
      <div className="message-body">
        <div className="message-label">
          {speaker}
          <time className="message-time" dateTime={message.source_timestamp || message.created_at}>
            {formatMessageTime(message.source_timestamp || message.created_at)}
          </time>
          {message.origin === "imported" && <small className="message-origin">历史导入</small>}
          {message.origin === "continued" && <small className="message-origin">续聊</small>}
        </div>
        {message.role === "assistant" ? (
          <AssistantReply
            content={message.content}
            waiting={waiting}
            streaming={streaming}
            revealing={revealing}
            onRevealComplete={onRevealComplete}
          />
        ) : <div className="message-text">{message.content}</div>}
        <ImageAttachments items={message.attachments} />
      </div>
    </article>
  );
}
