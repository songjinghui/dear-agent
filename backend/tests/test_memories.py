from companion import common
from companion.model_call_logs import finish_model_call, get_model_call_log, record_model_call
from companion.memory_routes import MemoryInput, create_memory, delete_memory, edit_memory, list_memories, set_memory_active
from tests.support import ApiFeatureTestCase


class MemoryFeatureTests(ApiFeatureTestCase):
    def test_create_edit_list_and_delete_memory(self) -> None:
        created = create_memory(MemoryInput(
            content="喜欢先听完再讨论建议", memory_type="semantic", importance=4,
        ))
        edited = edit_memory(created["id"], MemoryInput(
            content="喜欢先听完再给建议", memory_type="semantic", importance=5,
        ))
        self.assertEqual(edited["content"], "喜欢先听完再给建议")
        self.assertEqual(len(list_memories()), 1)

        self.assertEqual(delete_memory(created["id"]), {"deleted": True})
        self.assertEqual(list_memories(), [])

    def test_private_memory_level_is_persisted(self) -> None:
        created = create_memory(MemoryInput(
            content="严格私密的记忆", memory_type="episodic", sensitivity="private",
        ))

        self.assertEqual(created["sensitivity"], "private")
        self.assertEqual(list_memories()[0]["sensitivity"], "private")

    def test_deactivation_is_reversible_and_distinct_from_physical_deletion(self) -> None:
        created = create_memory(MemoryInput(content="用户喜欢电影", memory_type="semantic"))

        inactive = set_memory_active(created["id"], False)
        self.assertEqual(inactive["status"], "inactive")
        self.assertEqual(len(list_memories()), 1)
        self.assertEqual(set_memory_active(created["id"], True)["status"], "active")

        with common.connect() as db:
            actions = [row["action"] for row in db.execute(
                "SELECT json_extract(payload_json,'$.action') AS action FROM memory_outbox "
                "WHERE memory_id=? ORDER BY created_at,id", (created["id"],),
            )]
        self.assertEqual(actions, ["project", "delete", "project"])

    def test_delete_clears_projection_bodies_and_candidate_copy_but_keeps_bodyless_tombstone(self) -> None:
        created = create_memory(MemoryInput(content="待删除的记忆正文", memory_type="semantic"))
        with common.connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at) VALUES ('delete-session','test','now','now')"
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) "
                "VALUES ('delete-user','delete-session','user','原始聊天保留','now',1)"
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) "
                "VALUES ('delete-reply','delete-session','assistant','回复','now',2)"
            )
            db.execute(
                "INSERT INTO memory_operations(operation_id,user_message_id,reply_message_id,plan_json,status,created_at) "
                "VALUES ('delete-user','delete-user','delete-reply','{}','committed','now')"
            )
            db.execute(
                "INSERT INTO memory_suggestions(id,session_id,message_id,content,memory_type,importance,sensitivity,"
                "evidence,rationale,status,memory_id,created_at,updated_at) "
                "VALUES ('candidate','delete-session','delete-user','待删除的记忆正文','semantic',3,'normal','原文','',"
                "'approved',?,'now','now')", (created["id"],),
            )
            db.execute(
                "INSERT INTO memory_events(id,operation_id,memory_id,event_index,event_type,payload_json,created_at) "
                "VALUES ('event','delete-user',?,0,'assertion_created','待删除的记忆正文','now')", (created["id"],),
            )
            db.execute(
                "INSERT INTO memory_outbox(id,operation_id,memory_id,event_index,payload_json,status,created_at,updated_at) "
                "VALUES ('outbox','delete-user',?,0,'待删除的记忆正文','pending','now','now')", (created["id"],),
            )
            db.execute(
                "INSERT INTO memory_embeddings(memory_id,model,content_hash,vector_json) VALUES (?, 'm','h','[1]')",
                (created["id"],),
            )

        delete_memory(created["id"])

        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memories WHERE id=?", (created["id"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_events WHERE memory_id=?", (created["id"],)).fetchone()[0], 0)
            outbox = db.execute(
                "SELECT status,payload_json FROM memory_outbox WHERE memory_id=? ORDER BY projection_version DESC LIMIT 1",
                (created["id"],),
            ).fetchone()
            self.assertEqual(outbox["status"], "pending")
            self.assertEqual(__import__("json").loads(outbox["payload_json"]), {
                "action": "delete", "memory_id": created["id"], "projection_version": 2,
            })
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_embeddings WHERE memory_id=?", (created["id"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_suggestions WHERE memory_id=?", (created["id"],)).fetchone()[0], 0)
            tombstone = db.execute("SELECT * FROM memory_tombstones WHERE memory_id=?", (created["id"],)).fetchone()
            self.assertEqual(set(tombstone.keys()), {"memory_id", "deleted_at"})
            self.assertEqual(db.execute("SELECT content FROM messages WHERE id='delete-user'").fetchone()[0], "原始聊天保留")

    def test_delete_scrubs_escaped_current_and_historical_memory_text_from_model_logs(self):
        original = '旧正文：\n带有"引号"的内容'
        current = '新正文：\n更新后的"内容"'
        memory = create_memory(MemoryInput(content=original, memory_type="semantic", sensitivity="sensitive"))
        old_log = record_model_call(
            provider="test", model="test", purpose="chat",
            request={"messages": [{"role": "system", "content": f"记忆：{original}"}]},
        )
        finish_model_call(old_log, status="complete", response_preview=f"复述：{original}")
        edit_memory(memory["id"], MemoryInput(content=current, memory_type="semantic", sensitivity="sensitive"))
        current_log = record_model_call(
            provider="test", model="test", purpose="chat",
            request={"input": [{"role": "user", "content": f"记忆：{current}"}]},
        )

        delete_memory(memory["id"])

        old_detail = get_model_call_log(old_log)
        current_detail = get_model_call_log(current_log)
        self.assertNotIn(original, old_detail["request"]["messages"][0]["content"])
        self.assertNotIn(original, old_detail["response_preview"])
        self.assertNotIn(current, current_detail["request"]["input"][0]["content"])
