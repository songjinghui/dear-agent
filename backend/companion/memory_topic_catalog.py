"""Stable local topic catalog for organizing saved memories."""

from __future__ import annotations

MEMORY_TOPICS = (
    ("ai-response", "AI 的事实边界与回应偏好"),
    ("family", "家庭经历、亲属关系与责任"),
    ("emotional-awareness", "情绪觉察、自我理解与个人空间"),
    ("friendship", "友谊、亲密感与孤独"),
    ("university-friends", "大学友谊变化与旧关系经历"),
    ("colleagues", "同事、导师与同行关系"),
    ("career-learning", "职业、学习与工作价值"),
    ("interests-habits", "兴趣、日常习惯与感官偏好"),
    ("travel-leisure", "旅行与休闲偏好"),
    ("values-self-view", "价值观、成长与自我评价"),
    ("social-expression", "社交表达与互动习惯"),
    ("intimacy-boundaries", "亲密关系与身体边界"),
)
UNCATEGORIZED_TOPIC = ("uncategorized", "待整理")


def initialize_memory_topic_schema(db) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS memory_topics ("
        "id TEXT PRIMARY KEY,title TEXT NOT NULL,summary TEXT NOT NULL DEFAULT '',"
        "status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived')),"
        "sort_order INTEGER NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)"
    )
    rows = (UNCATEGORIZED_TOPIC, *MEMORY_TOPICS)
    for sort_order, (topic_id, title) in enumerate(rows):
        db.execute(
            "INSERT OR IGNORE INTO memory_topics(id,title,sort_order,created_at,updated_at) "
            "VALUES (?,?,?,'system','system')",
            (topic_id, title, sort_order),
        )
    memory_columns = {row["name"] for row in db.execute("PRAGMA table_info(memories)")}
    if "topic_id" not in memory_columns:
        db.execute("ALTER TABLE memories ADD COLUMN topic_id TEXT")
    db.execute(
        "UPDATE memories SET topic_id=? WHERE topic_id IS NULL OR topic_id=''",
        (UNCATEGORIZED_TOPIC[0],),
    )
