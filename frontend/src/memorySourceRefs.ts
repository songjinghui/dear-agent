import type { Memory, MemorySourceReference } from "./types";

/** 导入消息带 archive_id；日常对话消息只有会话与消息 ID。 */
export function memoryReferences(item: Pick<Memory, "source_refs">): MemorySourceReference[] {
  try {
    const references = JSON.parse(item.source_refs || "[]") as MemorySourceReference[];
    return references.filter((ref) => ref && typeof ref.session_id === "string" && typeof ref.message_id === "string"
      && (ref.archive_id == null || typeof ref.archive_id === "string"));
  } catch {
    return [];
  }
}

export function uniqueMemoryReferences(item: Pick<Memory, "source_refs">): MemorySourceReference[] {
  const bySource = new Map<string, MemorySourceReference>();
  for (const ref of memoryReferences(item)) {
    const key = `${typeof ref.archive_id === "string" ? "archive" : "conversation"}-${ref.session_id}`;
    const existing = bySource.get(key);
    if (!existing || (existing.source_deleted && !ref.source_deleted)) bySource.set(key, ref);
  }
  return [...bySource.values()];
}
