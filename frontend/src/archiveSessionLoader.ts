import { api } from "./api";
import type { ArchiveAnalysis, ArchivePage } from "./types";

export async function loadArchiveSession(
  sessionId: string,
  offset = 0,
  request: typeof api = api,
): Promise<{ data: ArchivePage; analysis: ArchiveAnalysis }> {
  const messagesPath = `/api/archives/sessions/${encodeURIComponent(sessionId)}/messages?limit=100&offset=${offset}`;
  const analysisPath = `/api/archives/sessions/${encodeURIComponent(sessionId)}/analysis`;
  const [data, analysis] = await Promise.all([
    request<ArchivePage>(messagesPath),
    request<ArchiveAnalysis>(analysisPath),
  ]);
  return { data, analysis };
}
