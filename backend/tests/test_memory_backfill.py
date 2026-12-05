import json
import asyncio
import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

from companion import common, memory_projection
from companion.memory_backfill import enqueue_existing_memory_backfill
from tests.support import ApiFeatureTestCase


class MemoryBackfillTests(ApiFeatureTestCase):
    def setUp(self):
        super().setUp()
        rows = [
            ("normal", "confirmed", "normal", "active", None),
            ("sensitive", "confirmed", "sensitive", "active", None),
            ("private", "confirmed", "private", "active", None),
            ("inactive", "confirmed", "normal", "inactive", None),
            ("unconfirmed", "pending", "normal", "active", None),
            ("expired", "confirmed", "normal", "active", "2000-01-01T00:00:00+00:00"),
        ]
        with common.connect() as db:
            for memory_id, confirmation, sensitivity, status, expires_at in rows:
                db.execute(
                    "INSERT INTO memories(id,content,memory_type,source,confirmation,sensitivity,created_at,updated_at,expires_at,status) "
                    "VALUES (?,?,'semantic','legacy',?,?,?, ?,?,?)",
                    (memory_id, f"test memory {memory_id}", confirmation, sensitivity,
                     "2020-01-01T00:00:00+00:00", "2020-01-01T00:00:00+00:00", expires_at, status),
                )

    def test_dry_run_counts_eligible_records_before_one_time_normalization_without_writing(self):
        with common.connect() as db:
            report = enqueue_existing_memory_backfill(db, apply=False)
            outbox_count = db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0]

        self.assertEqual(report.eligible, 3)
        self.assertEqual(report.enqueued, 0)
        self.assertEqual(report.already_covered, 0)
        self.assertEqual(report.sensitivity_to_normalize, 2)
        self.assertEqual(report.excluded, 3)
        self.assertEqual(outbox_count, 0)

    def test_apply_enqueues_once_and_repeated_backfill_is_idempotent(self):
        with common.connect() as db:
            first = enqueue_existing_memory_backfill(db, apply=True)
        with common.connect() as db:
            second = enqueue_existing_memory_backfill(db, apply=True)
            tasks = db.execute("SELECT memory_id,payload_json,status FROM memory_outbox").fetchall()
            sensitivities = {
                row["id"]: row["sensitivity"]
                for row in db.execute("SELECT id,sensitivity FROM memories")
            }

        self.assertEqual(first.enqueued, 3)
        self.assertEqual(first.already_covered, 0)
        self.assertEqual(second.enqueued, 0)
        self.assertEqual(second.already_covered, 3)
        self.assertEqual(len(tasks), 3)
        self.assertEqual({row["memory_id"] for row in tasks}, {"normal", "sensitive", "private"})
        self.assertEqual(set(sensitivities.values()), {"normal"})
        for row in tasks:
            payload = json.loads(row["payload_json"])
            self.assertEqual(payload["action"], "project")

    def test_repeated_migration_preserves_user_marked_sensitive_memory(self):
        from companion.memory_routes import MemoryInput, edit_memory

        with common.connect() as db:
            enqueue_existing_memory_backfill(db, apply=True)
        edit_memory("normal", MemoryInput(content="test memory normal", sensitivity="sensitive"))
        with common.connect() as db:
            report = enqueue_existing_memory_backfill(db, apply=True)
            sensitivity = db.execute("SELECT sensitivity FROM memories WHERE id='normal'").fetchone()[0]

        self.assertEqual(sensitivity, "sensitive")
        self.assertEqual(report.sensitivity_to_normalize, 0)

    def test_one_time_migration_normalizes_legacy_pending_model_labels(self):
        timestamp = common.now()
        with common.connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at) VALUES ('pending-session','test',?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) "
                "VALUES ('pending-message','pending-session','user','原文',?,1)", (timestamp,),
            )
            db.execute(
                "INSERT INTO memory_suggestions(id,session_id,message_id,content,memory_type,sensitivity,evidence,created_at,updated_at) "
                "VALUES ('suggestion','pending-session','pending-message','候选','semantic','sensitive','原文',?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_analysis_jobs(id,archive_id,session_id,status,created_at,updated_at) "
                "VALUES ('archive-job','archive','pending-session','complete',?,?)",
                (timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO archive_memory_candidates(id,job_id,archive_id,session_id,content,memory_type,evidence_type,sensitivity,created_at) "
                "VALUES ('archive-candidate','archive-job','archive','pending-session','档案候选','semantic','explicit_fact','private',?)",
                (timestamp,),
            )
            db.execute(
                "INSERT INTO archive_memory_candidate_organizations(id,job_id,status,groups_json,created_at,updated_at) "
                "VALUES ('organization','archive-job','complete',?,?,?)",
                (json.dumps([{"id": "group", "status": "pending", "sensitivity": "sensitive"}]), timestamp, timestamp),
            )
            db.commit()
            enqueue_existing_memory_backfill(db, apply=True)
            labels = (
                db.execute("SELECT sensitivity FROM memory_suggestions WHERE id='suggestion'").fetchone()[0],
                db.execute("SELECT sensitivity FROM archive_memory_candidates WHERE id='archive-candidate'").fetchone()[0],
                json.loads(db.execute(
                    "SELECT groups_json FROM archive_memory_candidate_organizations WHERE id='organization'",
                ).fetchone()[0])[0]["sensitivity"],
            )

        self.assertEqual(labels, ("normal", "normal", "normal"))

    def test_migration_normalizes_prepared_plan_before_its_replay(self):
        from companion import memory_ledger

        timestamp = common.now()
        user_message = {
            "id": "prepared-sensitive-operation", "session_id": "prepared-sensitive-session",
            "role": "user", "content": "原始用户消息", "created_at": timestamp,
            "speaker": "user", "sequence": 1,
        }
        plan = {
            "reply": "收到。", "candidate_overflow": 0,
            "created_memory_ids": ["prepared-sensitive-memory"],
            "suggestion_ids": ["prepared-sensitive-suggestion"], "explicit_memory": False,
            "candidates": [{
                "content": "旧模型标记的候选", "topic": "候选主题", "memory_type": "semantic",
                "importance": 3, "sensitivity": "sensitive", "evidence": "原始用户消息",
                "rationale": "旧模型标签", "expires_at": None, "auto_save": False,
                "suggestion_id": "prepared-sensitive-suggestion",
            }, {
                "content": "旧模型标记的记忆", "topic": "记忆主题", "memory_type": "semantic",
                "importance": 3, "sensitivity": "private", "evidence": "原始用户消息",
                "rationale": "旧模型标签", "expires_at": None, "auto_save": True,
                "memory_id": "prepared-sensitive-memory",
            }],
        }
        with common.connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at) VALUES (?,?,?,?)",
                (user_message["session_id"], "prepared plan replay", timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) "
                "VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)", user_message,
            )
            db.execute(
                "INSERT INTO memory_operations(operation_id,user_message_id,reply_message_id,plan_json,status,created_at) "
                "VALUES (?, ?, NULL, ?, 'prepared', ?)",
                (user_message["id"], user_message["id"], json.dumps(plan, ensure_ascii=False), timestamp),
            )
            db.commit()
            enqueue_existing_memory_backfill(db, apply=True)
            frozen_after_migration = json.loads(db.execute(
                "SELECT plan_json FROM memory_operations WHERE operation_id=?", (user_message["id"],),
            ).fetchone()[0])

        memory_ledger.commit_chat_turn(
            session_id=user_message["session_id"], session_origin="native", user_message=user_message,
            raw_answer='{"reply":"新答案","memory_candidates":[]}', index_message=lambda *_: None,
        )
        with common.connect() as db:
            suggestion = db.execute(
                "SELECT sensitivity FROM memory_suggestions WHERE id='prepared-sensitive-suggestion'",
            ).fetchone()
            memory = db.execute(
                "SELECT sensitivity FROM memories WHERE id='prepared-sensitive-memory'",
            ).fetchone()
            committed_plan = json.loads(db.execute(
                "SELECT plan_json FROM memory_operations WHERE operation_id=?", (user_message["id"],),
            ).fetchone()[0])

        self.assertEqual(frozen_after_migration["candidates"][0]["sensitivity"], "normal")
        self.assertEqual(frozen_after_migration["candidates"][1]["sensitivity"], "normal")
        self.assertEqual(suggestion["sensitivity"], "normal")
        self.assertEqual(memory["sensitivity"], "normal")
        self.assertEqual(committed_plan["candidates"][0]["sensitivity"], "normal")
        self.assertEqual(committed_plan["candidates"][1]["sensitivity"], "normal")

    def test_invalid_prepared_plan_rolls_back_migration_and_completion_marker(self):
        timestamp = common.now()
        user_message = {
            "id": "prepared-invalid-operation", "session_id": "prepared-invalid-session",
            "role": "user", "content": "原始用户消息", "created_at": timestamp,
            "speaker": "user", "sequence": 1,
        }
        with common.connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at) VALUES (?,?,?,?)",
                (user_message["session_id"], "invalid prepared plan", timestamp, timestamp),
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) "
                "VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)", user_message,
            )
            db.execute(
                "INSERT INTO memory_operations(operation_id,user_message_id,reply_message_id,plan_json,status,created_at) "
                "VALUES (?, ?, NULL, ?, 'prepared', ?)",
                (user_message["id"], user_message["id"], json.dumps({"reply": "收到"}), timestamp),
            )
            db.execute("UPDATE memories SET sensitivity='sensitive' WHERE id='normal'")
            db.commit()
            with self.assertRaisesRegex(RuntimeError, "invalid frozen plan"):
                enqueue_existing_memory_backfill(db, apply=True)
            sensitivity = db.execute(
                "SELECT sensitivity FROM memories WHERE id='normal'",
            ).fetchone()[0]
            migration_marker = db.execute(
                "SELECT 1 FROM settings WHERE key='memory_sensitivity_user_controlled_v1'",
            ).fetchone()

        self.assertEqual(sensitivity, "sensitive")
        self.assertIsNone(migration_marker)

    def test_current_projected_task_counts_as_already_covered(self):
        from companion.memory_projection import enqueue_memory_projection

        with common.connect() as db:
            enqueue_memory_projection(db, "normal", operation_id="legacy-projection")
            db.execute("UPDATE memory_outbox SET status='projected' WHERE operation_id='legacy-projection'")
            db.commit()
            report = enqueue_existing_memory_backfill(db, apply=True)
            rows = db.execute("SELECT * FROM memory_outbox WHERE memory_id='normal'").fetchall()

        self.assertEqual(report.enqueued, 2)
        self.assertEqual(report.already_covered, 1)
        self.assertEqual(len(rows), 1)

    def test_read_only_backfill_preview_handles_legacy_schema_without_outbox(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "legacy.sqlite3"
            db = sqlite3.connect(path)
            db.row_factory = sqlite3.Row
            db.executescript(
                "CREATE TABLE memories(id TEXT PRIMARY KEY,content TEXT NOT NULL,memory_type TEXT NOT NULL,"
                "confirmation TEXT NOT NULL,sensitivity TEXT NOT NULL,created_at TEXT NOT NULL,"
                "updated_at TEXT NOT NULL,expires_at TEXT);"
                "INSERT INTO memories VALUES ('legacy','only an old memory','semantic','confirmed','normal',"
                "'2020-01-01T00:00:00+00:00','2020-01-01T00:00:00+00:00',NULL);"
            )
            db.commit()
            db.execute("PRAGMA query_only=ON")
            report = enqueue_existing_memory_backfill(db, apply=False)
            tables = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            columns = {row["name"] for row in db.execute("PRAGMA table_info(memories)")}
            db.close()

        self.assertEqual(report.eligible, 1)
        self.assertEqual(report.planned, 1)
        self.assertEqual(report.enqueued, 0)
        self.assertNotIn("memory_outbox", tables)
        self.assertNotIn("status", columns)


@unittest.skipUnless(importlib.util.find_spec("graphiti_core"), "pinned Graphiti extra is not installed")
class GraphitiMemoryBackfillTests(ApiFeatureTestCase):
    def test_backfill_projects_eligible_legacy_memories_without_replaying_conversations(self):
        async def verify():
            timestamp = common.now()
            with common.connect() as db:
                db.execute(
                    "INSERT INTO memories(id,content,memory_type,source,confirmation,sensitivity,created_at,updated_at,status) "
                    "VALUES ('legacy-normal','一条已确认的旧记忆','semantic','legacy','confirmed','normal',?,?, 'active')",
                    (timestamp, timestamp),
                )
                db.execute(
                    "INSERT INTO memories(id,content,memory_type,source,confirmation,sensitivity,created_at,updated_at,status) "
                    "VALUES ('legacy-sensitive','一条敏感旧记忆','semantic','legacy','confirmed','sensitive',?,?, 'active')",
                    (timestamp, timestamp),
                )
                db.execute("INSERT INTO sessions(id,title,created_at,updated_at) VALUES ('old-session','old',?,?)", (timestamp, timestamp))
                db.execute(
                    "INSERT INTO messages(id,session_id,role,content,created_at,sequence) "
                    "VALUES ('old-message','old-session','user','原始历史对话不应回放',?,1)", (timestamp,),
                )
                db.commit()
                report = enqueue_existing_memory_backfill(db, apply=True)
            driver = await memory_projection.open_graph_driver(Path(self.temp_data.name) / "backfill.rl")
            try:
                while await memory_projection.process_next_projection(driver, "backfill-owner"):
                    pass
                facts, _, _ = await driver.execute_query(
                    "MATCH (n:Entity:MemoryFact) RETURN n.uuid AS uuid,n.summary AS content ORDER BY n.uuid"
                )
                edges, _, _ = await driver.execute_query(
                    "MATCH (:Entity)-[r:RELATES_TO {name:'HAS_MEMORY'}]->(:Entity:MemoryFact) RETURN count(r) AS count"
                )
                with common.connect() as db:
                    statuses = [row["status"] for row in db.execute("SELECT status FROM memory_outbox")]
            finally:
                await driver.close()

            self.assertEqual(report.enqueued, 2)
            self.assertEqual(facts, [
                {"uuid": "memory:backfill-owner:legacy-normal", "content": "一条已确认的旧记忆"},
                {"uuid": "memory:backfill-owner:legacy-sensitive", "content": "一条敏感旧记忆"},
            ])
            self.assertEqual(edges[0]["count"], 2)
            self.assertEqual(statuses, ["projected", "projected"])

        asyncio.run(verify())
