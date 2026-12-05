"""Local memory-topic listing and assignment endpoints."""

from __future__ import annotations

from .common import *  # noqa: F403


def list_memory_topics() -> list[dict]:
    with connect() as db:
        rows = db.execute(
            "SELECT t.id,t.title,t.summary,t.status,t.sort_order,COUNT(m.id) AS memory_count "
            "FROM memory_topics t LEFT JOIN memories m ON m.topic_id=t.id "
            "GROUP BY t.id ORDER BY t.sort_order,t.title"
        ).fetchall()
    return [dict(row) for row in rows]


def set_memory_topic(memory_id: str, topic_id: str) -> dict:
    with connect() as db:
        if not db.execute("SELECT 1 FROM memory_topics WHERE id=? AND status='active'", (topic_id,)).fetchone():
            raise HTTPException(422, "记忆主题不存在或已归档。")
        cursor = db.execute("UPDATE memories SET topic_id=? WHERE id=?", (topic_id, memory_id))
        if cursor.rowcount == 0:
            raise HTTPException(404, "记忆不存在。")
        row = db.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
    return dict(row)


class MemoryTopicInput(BaseModel):
    topic_id: str = Field(min_length=1, max_length=100)


@app.get("/api/memory-topics")
def get_memory_topics() -> list[dict]:
    return list_memory_topics()


@app.put("/api/memories/{memory_id}/topic")
def update_memory_topic(memory_id: str, payload: MemoryTopicInput) -> dict:
    return set_memory_topic(memory_id, payload.topic_id)
