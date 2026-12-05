import { useState } from "react";
import type { MemoryTopic } from "./types";

export function MemoryTopicSelect({ topics, topicId }: { topics: MemoryTopic[]; topicId: string }) {
  const [selectedTopic, setSelectedTopic] = useState(topicId);
  return <label className="field">
    <span>归属主题</span>
    <select name="topic_id" value={selectedTopic} onChange={(event) => setSelectedTopic(event.target.value)}>
      {topics.filter((topic) => topic.status === "active").map((topic) => <option key={topic.id} value={topic.id}>{topic.title}</option>)}
    </select>
    <small>仅用于本地分组展示，不改变记忆正文或来源。</small>
  </label>;
}
