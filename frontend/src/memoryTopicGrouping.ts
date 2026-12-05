import type { MemoryTopic } from "./types";

export type MemoryTopicGroup<T extends { topic_id?: string }> = {
  id: string;
  title: string;
  memories: T[];
};

export function groupMemoriesForDisplay<T extends { id: string; display_group_id?: string }>(memories: T[]): T[][] {
  const grouped = new Map<string, T[]>();
  for (const memory of memories) {
    const groupId = memory.display_group_id || memory.id;
    grouped.set(groupId, [...(grouped.get(groupId) || []), memory]);
  }
  return [...grouped.values()];
}

export function groupMemoriesByTopic<T extends { topic_id?: string }>(
  memories: T[],
  topics: Array<Pick<MemoryTopic, "id" | "title">>,
): MemoryTopicGroup<T>[] {
  const topicById = new Map(topics.map((topic) => [topic.id, topic]));
  const grouped = new Map<string, T[]>();
  for (const memory of memories) {
    const requestedTopicId = memory.topic_id || "";
    const topicId = topicById.has(requestedTopicId) ? requestedTopicId : "uncategorized";
    grouped.set(topicId, [...(grouped.get(topicId) || []), memory]);
  }
  return topics
    .filter((topic) => grouped.has(topic.id))
    .map((topic) => ({ id: topic.id, title: topic.title, memories: grouped.get(topic.id)! }));
}
