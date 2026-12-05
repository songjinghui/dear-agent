import type { AnalysisReference, ArchivePage, Message } from "./types";

type SourceRequest = <T>(path: string) => Promise<T>;
type SourceLocation = { messageId: string; offset: number };
type ResolveSourceLocation = (source: Pick<AnalysisReference, "archive_id" | "session_id" | "message_id">, request: SourceRequest) => Promise<SourceLocation>;

export async function loadMemorySourceConversation(
  source: Pick<AnalysisReference, "archive_id" | "session_id" | "message_id">,
  resolveLocation: ResolveSourceLocation,
  request: SourceRequest,
) {
  const location = await resolveLocation(source, request);
  const path = `/api/archives/sessions/${encodeURIComponent(source.session_id)}/messages?limit=100&offset=${location.offset}`;
  const conversation = await request<ArchivePage>(path);
  if (conversation.session.id !== source.session_id || conversation.session.import_id !== source.archive_id
    || !conversation.items.some((message) => message.id === location.messageId)) {
    throw new Error("来源会话或原消息与记忆中的来源键不匹配。");
  }
  return {
    conversation: { ...conversation, items: conversation.items.map((message) => ({ ...message, origin: "imported" as const })) },
    targetMessageId: location.messageId,
  };
}

/** 日常对话来源：读取该会话消息，确认原消息仍在会话中。 */
export async function loadNativeSourceConversation(
  source: Pick<AnalysisReference, "session_id" | "message_id">,
  request: SourceRequest,
) {
  const messages = await request<Message[]>(`/api/sessions/${encodeURIComponent(source.session_id)}/messages`);
  if (!messages.some((message) => message.id === source.message_id)) {
    throw new Error("来源会话或原消息与记忆中的来源键不匹配。");
  }
  return { sessionId: source.session_id, messageId: source.message_id };
}
