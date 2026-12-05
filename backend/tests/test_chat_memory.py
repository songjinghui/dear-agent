import asyncio
import json
from types import SimpleNamespace
from unittest.mock import patch

from companion import chat_routes, common, memory_ledger
from companion.memory_routes import delete_memory
from companion.session_routes import SessionInput, create_session, list_messages
from tests.support import ApiFeatureTestCase


class ChatMemoryFeatureTests(ApiFeatureTestCase):
    def _auto_memory_response(self) -> str:
        return json.dumps({
            "reply": "我会记住这个偏好。",
            "memory_candidates": [{
                "content": "用户喜欢简洁的回复", "memory_type": "semantic", "importance": 3,
                "sensitivity": "normal", "evidence": "我喜欢简洁的回复，以后也按这个来。",
                "rationale": "稳定偏好", "topic": "沟通偏好",
            }],
        }, ensure_ascii=False)

    def _run_memory_turn(self, session_id: str, raw: str, *, index_message=None):
        settings = {
            **common.read_settings(), "provider": "openai-compatible", "api_protocol": "chat_completions",
            "base_url": "https://api.example.com/v1", "model": "test-model",
            "use_memories_in_cloud": False, "allow_sensitive_memories": False,
            "use_archive_history": False, "use_vector_memory_search": False,
        }
        patches = [
            patch.object(chat_routes, "read_settings", return_value=settings),
            patch.object(chat_routes.keyring, "get_password", return_value="test-key"),
            patch.object(chat_routes, "retrieval_query", return_value=""),
            patch.object(chat_routes, "prepare_direct_api_context", return_value=SimpleNamespace(memory_context="")),
            patch.object(chat_routes, "call_with_context_retry", return_value=raw),
        ]
        if index_message is not None:
            patches.append(patch.object(chat_routes, "index_message", side_effect=index_message))
        for item in patches:
            item.start()
        try:
            return asyncio.run(chat_routes.chat(chat_routes.ChatInput(
                session_id=session_id, content="我喜欢简洁的回复，以后也按这个来。",
            )))
        finally:
            for item in reversed(patches):
                item.stop()

    def test_explicit_low_risk_candidate_is_committed_as_confirmed_memory_with_outbox(self) -> None:
        session = create_session(SessionInput(title="自动记忆"))

        result = self._run_memory_turn(session["id"], self._auto_memory_response())

        with common.connect() as db:
            memories = db.execute("SELECT content,confirmation,sensitivity,expires_at FROM memories").fetchall()
            outbox_count = db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0]
            operation = db.execute(
                "SELECT operation_id,plan_json,status FROM memory_operations WHERE operation_id=?",
                (result["user_message"]["id"],),
            ).fetchone()
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0]["confirmation"], "confirmed")
        self.assertEqual(memories[0]["sensitivity"], "normal")
        self.assertIsNone(memories[0]["expires_at"])
        self.assertEqual(outbox_count, 1)
        self.assertIsNotNone(operation)
        self.assertTrue(operation["plan_json"])

    def test_failed_assistant_commit_does_not_leave_candidate_or_operation_half_saved(self) -> None:
        session = create_session(SessionInput(title="原子提交"))
        calls = 0

        def fail_on_assistant_index(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("injected assistant-index failure")

        with self.assertRaisesRegex(RuntimeError, "injected assistant-index failure"):
            self._run_memory_turn(session["id"], self._auto_memory_response(), index_message=fail_on_assistant_index)

        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages WHERE role='assistant'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_suggestions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 0)
            user_message = dict(db.execute(
                "SELECT * FROM messages WHERE role='user' ORDER BY sequence DESC LIMIT 1",
            ).fetchone())
            operation = db.execute(
                "SELECT status,plan_json FROM memory_operations WHERE operation_id=?",
                (user_message["id"],),
            ).fetchone()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0], 0)
            self.assertEqual(operation["status"], "prepared")
            self.assertIn("我喜欢简洁的回复，以后也按这个来。", operation["plan_json"])

        with patch.object(memory_ledger, "parse_agent_response", side_effect=AssertionError("frozen plan must win")):
            replay = memory_ledger.commit_chat_turn(
                session_id=session["id"], session_origin="native", user_message=user_message,
                raw_answer='{"reply":"不同的新回复","memory_candidates":[]}', index_message=lambda *_: None,
            )

        self.assertEqual(replay["assistant_message"]["content"], "我会记住这个偏好。")
        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages WHERE role='assistant'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0], 1)

    def test_committed_operation_replay_reads_frozen_plan_without_reextracting(self) -> None:
        session = create_session(SessionInput(title="计划冻结"))
        first = self._run_memory_turn(session["id"], self._auto_memory_response())
        with common.connect() as db:
            frozen_plan = db.execute(
                "SELECT plan_json FROM memory_operations WHERE operation_id=?",
                (first["user_message"]["id"],),
            ).fetchone()["plan_json"]

        with patch.object(memory_ledger, "parse_agent_response", side_effect=AssertionError("must reuse frozen plan")):
            replay = memory_ledger.commit_chat_turn(
                session_id=session["id"], session_origin="native", user_message=first["user_message"],
                raw_answer='{"reply":"不同的新答案","memory_candidates":[]}', index_message=lambda *_: None,
            )

        self.assertEqual(replay["assistant_message"]["id"], first["assistant_message"]["id"])
        self.assertEqual(replay["plan_json"], frozen_plan)

    def test_prepared_plan_does_not_overwrite_memory_edited_before_replay(self) -> None:
        from companion.memory_routes import MemoryInput, create_memory, edit_memory

        session = create_session(SessionInput(title="计划与后续修改"))
        memory = create_memory(MemoryInput(content="用户喜欢简洁的回复", memory_type="semantic"))
        user_message = {
            "id": "prepared-edit-operation", "session_id": session["id"], "role": "user",
            "content": "我喜欢简洁的回复，以后也按这个来。", "created_at": common.now(),
            "speaker": "user", "sequence": 1,
        }
        with common.connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) "
                "VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)", user_message,
            )

        memory_ledger._freeze_operation_plan(
            user_message["id"], user_message, self._auto_memory_response(), None,
        )
        edit_memory(memory["id"], MemoryInput(content="用户更喜欢详细的回复", memory_type="semantic"))
        memory_ledger.commit_chat_turn(
            session_id=session["id"], session_origin="native", user_message=user_message,
            raw_answer=self._auto_memory_response(), index_message=lambda *_: None,
        )

        with common.connect() as db:
            current = db.execute("SELECT content FROM memories WHERE id=?", (memory["id"],)).fetchone()
        self.assertEqual(current["content"], "用户更喜欢详细的回复")

    def test_deleted_memory_redacts_prepared_plan_without_breaking_replay(self) -> None:
        session = create_session(SessionInput(title="删除与重放"))
        calls = 0

        def fail_on_assistant_index(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("fail before assistant commit")

        with self.assertRaisesRegex(RuntimeError, "fail before assistant commit"):
            self._run_memory_turn(session["id"], self._auto_memory_response(), index_message=fail_on_assistant_index)

        with common.connect() as db:
            user_message = dict(db.execute(
                "SELECT * FROM messages WHERE role='user' ORDER BY sequence DESC LIMIT 1",
            ).fetchone())
            plan = json.loads(db.execute(
                "SELECT plan_json FROM memory_operations WHERE operation_id=?", (user_message["id"],),
            ).fetchone()["plan_json"])
        memory_id = plan["created_memory_ids"][0]
        delete_memory(memory_id)

        with patch.object(memory_ledger, "parse_agent_response", side_effect=AssertionError("must reuse redacted plan")):
            replay = memory_ledger.commit_chat_turn(
                session_id=session["id"], session_origin="native", user_message=user_message,
                raw_answer='{"reply":"new","memory_candidates":[]}', index_message=lambda *_: None,
            )

        self.assertEqual(replay["assistant_message"]["content"], "我会记住这个偏好。")
        with common.connect() as db:
            persisted = json.loads(db.execute(
                "SELECT plan_json FROM memory_operations WHERE operation_id=?", (user_message["id"],),
            ).fetchone()["plan_json"])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 0)
        self.assertTrue(persisted["redacted"])
        self.assertEqual(persisted["candidates"], [])

    def test_explicit_memory_instruction_saves_and_confirms(self) -> None:
        session = create_session(SessionInput(title="记忆指令检查"))
        with patch.object(chat_routes, "index_message"):
            result = asyncio.run(chat_routes.chat(chat_routes.ChatInput(
                session_id=session["id"], content="记住这个：我正在接受抑郁症治疗",
            )))

        self.assertEqual(result["assistant_message"]["role"], "assistant")
        with common.connect() as db:
            memory = db.execute("SELECT content,sensitivity FROM memories").fetchone()
        self.assertEqual(memory["content"], "我正在接受抑郁症治疗")
        self.assertEqual(memory["sensitivity"], "normal")
        messages = list_messages(session["id"])
        self.assertEqual([item["role"] for item in messages], ["user", "assistant"])
