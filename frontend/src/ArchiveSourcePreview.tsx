import { useRef, useState } from "react";
import { api } from "./api";
import { ImageAttachments } from "./ImageAttachments";
import type { AnalysisReference, Message } from "./types";
import "./ArchiveSourcePreview.css";

type Props = {
  reference: AnalysisReference;
  label: string;
};

export function ArchiveSourcePreview({ reference, label }: Props) {
  const requested = useRef(false);
  const [message, setMessage] = useState<Message | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function loadSource() {
    if (requested.current) return;
    requested.current = true;
    setLoading(true);
    const path = `/api/archives/${encodeURIComponent(reference.archive_id)}/sessions/${encodeURIComponent(reference.session_id)}/messages/${encodeURIComponent(reference.message_id)}`;
    try {
      setMessage(await api<Message>(path));
    } catch {
      setError("原始消息不可用：档案可能已删除，或来源引用已失效。");
    } finally {
      setLoading(false);
    }
  }

  return <details className="archive-source-preview" onToggle={(event) => { if (event.currentTarget.open) void loadSource(); }}>
    <summary>{label}</summary>
    {loading && <p role="status">正在读取原始消息…</p>}
    {error && <p className="archive-source-unavailable" role="status">{error}</p>}
    {message && <article className="archive-source-message">
      <div><strong>{message.speaker_label || message.speaker || message.role}</strong><small>{message.source_timestamp || message.created_at} · #{message.sequence}</small></div>
      <p>{message.content}</p>
      <ImageAttachments items={message.attachments} />
    </article>}
  </details>;
}
