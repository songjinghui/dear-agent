"""SQLite migrations for durable memory operation records."""

from __future__ import annotations

import re


def migrate_memory_operations(db) -> None:
    """Rebuild legacy operation constraints for prepared, not-yet-replied plans."""
    schema = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='memory_operations'",
    ).fetchone()
    if not schema:
        return
    columns = {row["name"]: dict(row) for row in db.execute("PRAGMA table_info(memory_operations)")}
    operation_sql = schema["sql"] or ""
    reply_is_nullable = "reply_message_id" in columns and not columns["reply_message_id"]["notnull"]
    supports_prepared = bool(re.search(r"['\"]prepared['\"]", operation_sql, re.IGNORECASE))
    if reply_is_nullable and supports_prepared:
        return

    foreign_keys_were_enabled = db.execute("PRAGMA foreign_keys").fetchone()[0]
    db.commit()
    db.execute("PRAGMA foreign_keys=OFF")
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("ALTER TABLE memory_operations RENAME TO memory_operations_legacy")
        db.execute("ALTER TABLE memory_events RENAME TO memory_events_legacy")
        db.execute(
            "CREATE TABLE memory_operations ("
            "operation_id TEXT PRIMARY KEY,"
            "user_message_id TEXT NOT NULL UNIQUE REFERENCES messages(id) ON DELETE CASCADE,"
            "reply_message_id TEXT UNIQUE REFERENCES messages(id) ON DELETE CASCADE,"
            "plan_json TEXT NOT NULL,"
            "status TEXT NOT NULL CHECK(status IN ('prepared','committed','candidate_overflow')),"
            "created_at TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO memory_operations(operation_id,user_message_id,reply_message_id,plan_json,status,created_at) "
            "SELECT operation_id,user_message_id,reply_message_id,plan_json,status,created_at "
            "FROM memory_operations_legacy"
        )
        db.execute(
            "CREATE TABLE memory_events ("
            "id TEXT PRIMARY KEY,"
            "operation_id TEXT NOT NULL REFERENCES memory_operations(operation_id) ON DELETE CASCADE,"
            "memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,"
            "event_index INTEGER NOT NULL,"
            "event_type TEXT NOT NULL,"
            "payload_json TEXT NOT NULL,"
            "created_at TEXT NOT NULL,"
            "UNIQUE(operation_id,event_index))"
        )
        db.execute(
            "INSERT INTO memory_events(id,operation_id,memory_id,event_index,event_type,payload_json,created_at) "
            "SELECT id,operation_id,memory_id,event_index,event_type,payload_json,created_at "
            "FROM memory_events_legacy"
        )
        db.execute("DROP TABLE memory_events_legacy")
        db.execute("DROP TABLE memory_operations_legacy")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        if db.in_transaction:
            db.rollback()
        db.execute(f"PRAGMA foreign_keys={'ON' if foreign_keys_were_enabled else 'OFF'}")
