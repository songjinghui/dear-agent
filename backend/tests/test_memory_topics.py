import sqlite3
import tempfile
from pathlib import Path
from unittest import TestCase

from companion import common
from companion.memory_routes import MemoryInput, create_memory, edit_memory, list_memories
from companion.memory_topics import list_memory_topics, set_memory_topic
from tests.support import ApiFeatureTestCase


class MemoryTopicFeatureTests(ApiFeatureTestCase):
    def test_assignment_persists_without_changing_fact_or_projection(self):
        created = create_memory(MemoryInput(content="用户喜欢有深度的交流", memory_type="semantic"))
        with common.connect() as db:
            projection_count = db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0]

        moved = set_memory_topic(created["id"], "friendship")

        self.assertEqual(moved["topic_id"], "friendship")
        self.assertEqual(moved["content"], created["content"])
        self.assertEqual(moved["source"], created["source"])
        self.assertEqual(list_memories()[0]["topic_id"], "friendship")
        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0], projection_count)
        edited = edit_memory(created["id"], MemoryInput(content=created["content"], memory_type="semantic"))
        self.assertEqual(edited["topic_id"], "friendship")
        friendship = next(topic for topic in list_memory_topics() if topic["id"] == "friendship")
        self.assertEqual(friendship["memory_count"], 1)
        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0], projection_count + 1)

    def test_new_memory_defaults_to_uncategorized(self):
        created = create_memory(MemoryInput(content="新记忆", memory_type="semantic"))

        self.assertEqual(created["topic_id"], "uncategorized")

    def test_edit_payload_cannot_change_topic_as_a_projection_side_effect(self):
        created = create_memory(MemoryInput(
            content="用户喜欢有深度的交流", memory_type="semantic", topic_id="friendship",
        ))

        edited = edit_memory(created["id"], MemoryInput(
            content=created["content"], memory_type="semantic", topic_id="career-learning",
        ))

        self.assertEqual(edited["topic_id"], "friendship")


class MemoryTopicMigrationTests(TestCase):
    def setUp(self):
        self.temp_data = tempfile.TemporaryDirectory(prefix="memory-topic-migration-", dir=Path(__file__).parent)
        self.original_data_dir = common.DATA_DIR
        self.original_db_path = common.DB_PATH
        common.DATA_DIR = Path(self.temp_data.name)
        common.DB_PATH = common.DATA_DIR / "legacy.sqlite3"

    def tearDown(self):
        common.DATA_DIR = self.original_data_dir
        common.DB_PATH = self.original_db_path
        self.temp_data.cleanup()

    def test_legacy_memory_gets_uncategorized_topic(self):
        legacy = sqlite3.connect(common.DB_PATH)
        try:
            legacy.execute(
                "CREATE TABLE memories(id TEXT PRIMARY KEY,content TEXT NOT NULL,memory_type TEXT NOT NULL,"
                "importance INTEGER NOT NULL DEFAULT 3,source TEXT NOT NULL,confirmation TEXT NOT NULL,"
                "sensitivity TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,expires_at TEXT)"
            )
            legacy.execute(
                "INSERT INTO memories(id,content,memory_type,source,confirmation,sensitivity,created_at,updated_at) "
                "VALUES ('legacy','保留原文','semantic','旧来源','confirmed','normal','t','t')"
            )
            legacy.commit()
        finally:
            legacy.close()

        common.initialize()

        with common.connect() as db:
            memory = db.execute("SELECT content,source,topic_id FROM memories WHERE id='legacy'").fetchone()
        self.assertEqual(tuple(memory), ("保留原文", "旧来源", "uncategorized"))
