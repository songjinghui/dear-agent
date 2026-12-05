import "./MemoryTopicGroups.css";
import { labels } from "./constants";
import { groupMemoriesByTopic, groupMemoriesForDisplay } from "./memoryTopicGrouping";
import { uniqueMemoryReferences } from "./memorySourceRefs";
import type { Memory, MemorySourceReference, MemoryTopic, Session } from "./types";

type Props = {
  memories: Memory[];
  topics: MemoryTopic[];
  sessions: Pick<Session, "id" | "title">[];
  searching: boolean;
  onEdit: (memory: Memory) => void;
  onDelete: (memory: Memory) => void;
  onOpenSource: (reference: MemorySourceReference) => void;
};

function sourceLabel(ref: MemorySourceReference, sessionTitles: Record<string, string>) {
  const title = ref.session_title || sessionTitles[ref.session_id] || (typeof ref.archive_id === "string" ? "导入会话" : "对话");
  return typeof ref.archive_id === "string" ? `《${title}》` : `对话《${title}》`;
}

export function MemoryTopicGroups({ memories, topics, sessions, searching, onEdit, onDelete, onOpenSource }: Props) {
  const groups = groupMemoriesByTopic(memories, topics);
  const sessionTitles = Object.fromEntries(sessions.map((session) => [session.id, session.title]));
  if (!groups.length) {
    return <div className="empty-state"><div>✳</div><h3>{searching ? "没有找到相关记忆" : "这里还没有记忆"}</h3><p>{searching ? "试试其他关键词。" : "你可以手动添加，或在对话中说「记住这个：…」。"}</p></div>;
  }

  return <div className="memory-topic-groups">
    <p className="memory-group-info">开启设置中的“本机向量语义检索”后，同一主题下语义相近的偏好或经历会合并显示；原始记忆和来源仍分别保留。</p>
    {groups.map((group) => {
      const cards = groupMemoriesForDisplay(group.memories);
      return <section className="memory-topic-section" key={group.id}>
        <header className="memory-topic-heading"><h2>{group.title}</h2><span>{group.memories.length} 条</span></header>
        <div className="memory-grid">{cards.map((items) => {
          const first = items[0];
          return <article className="memory-card" key={first.display_group_id || first.id}>
            <div className="memory-card-top"><span className={`memory-type type-${first.memory_type}`}>{labels[first.memory_type]}</span><span className="memory-date">{new Date(first.updated_at).toLocaleDateString("zh-CN")}</span></div>
            {items.length > 1 && <small className="memory-group-note">相近偏好或经历 · {items.length} 条原始记忆</small>}
            {items.map((item) => <div className="memory-card-entry" key={item.id}>
              <p>{item.content}</p>
              {item.source === "导入档案审核采纳" && <small className="memory-source">来自导入会话分析</small>}
              {uniqueMemoryReferences(item).length > 0 && <div className="memory-source-links" aria-label="记忆来源会话">
                {uniqueMemoryReferences(item).map((ref) => <button className="memory-source-link" key={`${typeof ref.archive_id === "string" ? "archive" : "conversation"}-${ref.session_id}`} disabled={ref.source_deleted} aria-label={`打开${sourceLabel(ref, sessionTitles)}并定位原消息`} title={ref.source_deleted ? "来源会话已删除" : `打开${sourceLabel(ref, sessionTitles)}并定位原消息`} onClick={() => onOpenSource(ref)}>
                  {ref.source_deleted ? "来源已删除" : sourceLabel(ref, sessionTitles)}
                </button>)}
              </div>}
              <div className="memory-card-bottom"><span>{item.sensitivity === "private" ? "⊘ 严格私密" : item.sensitivity === "sensitive" ? "◉ 敏感" : `重要度 ${item.importance}/5`}</span><div><button onClick={() => onEdit(item)}>编辑</button><button className="delete-button" onClick={() => onDelete(item)}>删除</button></div></div>
            </div>)}
          </article>;
        })}</div>
      </section>;
    })}
  </div>;
}
