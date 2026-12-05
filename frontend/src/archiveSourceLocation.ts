import type { AnalysisReference } from "./types";

type ExactSourceMessage = { archive_id: string; session_id: string; id: string; page_offset: number };
type SourceRequest = <T>(path: string) => Promise<T>;

export async function resolveArchiveSourceLocation(
  source: Pick<AnalysisReference, "archive_id" | "session_id" | "message_id">,
  request: SourceRequest,
) {
  const path = `/api/archives/${encodeURIComponent(source.archive_id)}/sessions/${encodeURIComponent(source.session_id)}/messages/${encodeURIComponent(source.message_id)}`;
  const message = await request<ExactSourceMessage>(path);
  if (message.archive_id !== source.archive_id || message.session_id !== source.session_id || message.id !== source.message_id) {
    throw new Error("Source key mismatch: exact archive message did not match the requested source.");
  }
  if (!Number.isInteger(message.page_offset) || message.page_offset < 0 || message.page_offset % 100 !== 0) {
    throw new Error("The exact source message has no valid archive page offset.");
  }
  return { messageId: message.id, offset: message.page_offset };
}
