import json
import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase

from companion import common


class MemorySchemaMigrationTests(TestCase):
    def setUp(self):
        self.temp_data = tempfile.TemporaryDirectory(prefix="memory-migration-")
        self.original_data_dir = common.DATA_DIR
        self.original_db_path = common.DB_PATH
        common.DATA_DIR = Path(self.temp_data.name)
        common.DB_PATH = common.DATA_DIR / "legacy.sqlite3"

    def tearDown(self):
        common.DATA_DIR = self.original_data_dir
        common.DB_PATH = self.original_db_path
        self.temp_data.cleanup()

    def test_existing_sqlite_memories_and_legacy_outbox_survive_schema_upgrade(self):
        legacy = sqlite3.connect(common.DB_PATH)
        try:
            db = legacy
            db.executescript(
                """
                CREATE TABLE sessions(id TEXT PRIMARY KEY,title TEXT NOT NULL,created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,mode TEXT NOT NULL DEFAULT 'chat',origin TEXT NOT NULL DEFAULT 'native');
                CREATE TABLE messages(id TEXT PRIMARY KEY,session_id TEXT NOT NULL,role TEXT NOT NULL,
                    content TEXT NOT NULL,created_at TEXT NOT NULL,speaker TEXT NOT NULL DEFAULT '',
                    sequence INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE memories(id TEXT PRIMARY KEY,content TEXT NOT NULL,memory_type TEXT NOT NULL,
                    importance INTEGER NOT NULL DEFAULT 3,source TEXT NOT NULL,confirmation TEXT NOT NULL,
                    sensitivity TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,expires_at TEXT);
                CREATE TABLE memory_operations(operation_id TEXT PRIMARY KEY,user_message_id TEXT NOT NULL,
                    reply_message_id TEXT NOT NULL,plan_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('committed','candidate_overflow')),created_at TEXT NOT NULL);
                CREATE TABLE memory_outbox(
                    id TEXT PRIMARY KEY,operation_id TEXT NOT NULL REFERENCES memory_operations(operation_id) ON DELETE CASCADE,
                    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,event_index INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,status TEXT NOT NULL CHECK(status IN ('pending','projected','cleanup_pending')),
                    created_at TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(operation_id,event_index));
                INSERT INTO sessions(id,title,created_at,updated_at) VALUES ('s','legacy','t','t');
                INSERT INTO messages(id,session_id,role,content,created_at) VALUES ('u','s','user','legacy','t');
                INSERT INTO memories(id,content,memory_type,source,confirmation,sensitivity,created_at,updated_at)
                    VALUES ('m','旧 SQLite 记忆','semantic','旧版本','confirmed','normal','t','t');
                INSERT INTO memory_operations(operation_id,user_message_id,reply_message_id,plan_json,status,created_at)
                    VALUES ('op','u','a','{}','committed','t');
                INSERT INTO memory_outbox(id,operation_id,memory_id,event_index,payload_json,status,created_at,updated_at)
                    VALUES ('outbox','op','m',0,'旧任务','cleanup_pending','t','t');
                """
            )
        finally:
            legacy.close()

        common.initialize()

        with common.connect() as db:
            memory = db.execute("SELECT content,status,source_refs FROM memories WHERE id='m'").fetchone()
            outbox = db.execute(
                "SELECT payload_json,status,attempts,available_at,projection_version FROM memory_outbox WHERE id='outbox'",
            ).fetchone()
            foreign_keys = db.execute("PRAGMA foreign_key_list(memory_outbox)").fetchall()
        self.assertEqual(memory["content"], "旧 SQLite 记忆")
        self.assertEqual(memory["status"], "active")
        self.assertEqual(memory["source_refs"], "[]")
        self.assertEqual(outbox["payload_json"], "旧任务")
        self.assertEqual(outbox["status"], "pending")
        self.assertEqual(outbox["attempts"], 0)
        self.assertEqual(outbox["available_at"], "t")
        self.assertEqual(outbox["projection_version"], 0)
        self.assertEqual(foreign_keys, [])

    def test_strict_legacy_operation_schema_can_commit_a_new_chat_turn_after_upgrade(self):
        legacy = sqlite3.connect(common.DB_PATH)
        try:
            legacy.executescript(
                """
                CREATE TABLE sessions(id TEXT PRIMARY KEY,title TEXT NOT NULL,created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,mode TEXT NOT NULL DEFAULT 'chat',origin TEXT NOT NULL DEFAULT 'native');
                CREATE TABLE messages(id TEXT PRIMARY KEY,session_id TEXT NOT NULL,role TEXT NOT NULL,
                    content TEXT NOT NULL,created_at TEXT NOT NULL,speaker TEXT NOT NULL DEFAULT '',
                    sequence INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE memories(id TEXT PRIMARY KEY,content TEXT NOT NULL,memory_type TEXT NOT NULL,
                    importance INTEGER NOT NULL DEFAULT 3,source TEXT NOT NULL,confirmation TEXT NOT NULL,
                    sensitivity TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,expires_at TEXT);
                CREATE TABLE memory_operations(operation_id TEXT PRIMARY KEY,user_message_id TEXT NOT NULL UNIQUE,
                    reply_message_id TEXT NOT NULL UNIQUE,plan_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('committed','candidate_overflow')),created_at TEXT NOT NULL);
                CREATE TABLE memory_events(id TEXT PRIMARY KEY,
                    operation_id TEXT NOT NULL REFERENCES memory_operations(operation_id) ON DELETE CASCADE,
                    memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,event_index INTEGER NOT NULL,
                    event_type TEXT NOT NULL,payload_json TEXT NOT NULL,created_at TEXT NOT NULL,
                    UNIQUE(operation_id,event_index));
                INSERT INTO sessions(id,title,created_at,updated_at) VALUES ('legacy-session','legacy','t','t');
                INSERT INTO messages(id,session_id,role,content,created_at) VALUES ('legacy-user','legacy-session','user','legacy','t');
                INSERT INTO messages(id,session_id,role,content,created_at) VALUES ('legacy-reply','legacy-session','assistant','old reply','t');
                INSERT INTO memories(id,content,memory_type,source,confirmation,sensitivity,created_at,updated_at)
                    VALUES ('legacy-memory','旧事实','semantic','旧版本','confirmed','normal','t','t');
                INSERT INTO memory_operations(operation_id,user_message_id,reply_message_id,plan_json,status,created_at)
                    VALUES ('legacy-op','legacy-user','legacy-reply','{}','committed','t');
                INSERT INTO memory_events(id,operation_id,memory_id,event_index,event_type,payload_json,created_at)
                    VALUES ('legacy-event','legacy-op','legacy-memory',0,'assertion_created','{}','t');
                """
            )
        finally:
            legacy.close()

        common.initialize()

        from companion.memory_ledger import commit_chat_turn

        user_message = {
            "id": "new-user", "session_id": "legacy-session", "role": "user",
            "content": "你好", "created_at": common.now(), "speaker": "user", "sequence": 99,
        }
        with common.connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) "
                "VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)", user_message,
            )

        result = commit_chat_turn(
            session_id="legacy-session", session_origin="native", user_message=user_message,
            raw_answer=json.dumps({"reply": "新回复", "memory_candidates": []}, ensure_ascii=False),
            index_message=lambda *_args: None,
        )

        with common.connect() as db:
            operation = db.execute(
                "SELECT reply_message_id,status FROM memory_operations WHERE operation_id='new-user'",
            ).fetchone()
            old_operation = db.execute(
                "SELECT reply_message_id,status FROM memory_operations WHERE operation_id='legacy-op'",
            ).fetchone()
            old_event = db.execute(
                "SELECT operation_id,memory_id,event_type FROM memory_events WHERE id='legacy-event'",
            ).fetchone()
            event_foreign_keys = db.execute("PRAGMA foreign_key_list(memory_events)").fetchall()
            foreign_key_errors = db.execute("PRAGMA foreign_key_check").fetchall()
        self.assertEqual(operation["status"], "committed")
        self.assertEqual(operation["reply_message_id"], result["assistant_message"]["id"])
        self.assertEqual(old_operation["reply_message_id"], "legacy-reply")
        self.assertEqual(old_operation["status"], "committed")
        self.assertEqual(dict(old_event), {
            "operation_id": "legacy-op", "memory_id": "legacy-memory", "event_type": "assertion_created",
        })
        self.assertEqual({row["table"] for row in event_foreign_keys}, {"memories", "memory_operations"})
        self.assertEqual(foreign_key_errors, [])
