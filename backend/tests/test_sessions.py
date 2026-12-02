import json

from fastapi import HTTPException

from companion.session_routes import (
    SessionInput, SessionModeInput, SessionTitleInput, create_session, delete_session,
    get_session_chat_status, list_messages, list_sessions, rename_session, set_session_mode,
)
from companion.common import connect, now
from companion.model_call_logs import finish_model_call, record_model_call
from tests.support import ApiFeatureTestCase


class SessionFeatureTests(ApiFeatureTestCase):
    def test_chat_status_tracks_a_pending_request_and_clears_after_reply_is_saved(self) -> None:
        session = create_session(SessionInput(title="回复恢复"))
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) VALUES (?,?,?,?,?,?)",
                ("pending-user", session["id"], "user", "正在等待回复", now(), 1),
            )
        log_id = record_model_call(
            provider="openai-compatible", model="test-model", purpose="对话",
            request={"messages": [{"role": "user", "content": "正在等待回复"}]}, session_id=session["id"],
        )

        self.assertEqual(get_session_chat_status(session["id"])["status"], "processing")

        finish_model_call(log_id, status="complete", response_preview="已经回复")
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) VALUES (?,?,?,?,?,?)",
                ("pending-assistant", session["id"], "assistant", "已经回复", now(), 2),
            )
        self.assertEqual(get_session_chat_status(session["id"])["status"], "idle")

    def test_unanswered_user_message_is_reported_as_interrupted_after_failed_call(self) -> None:
        session = create_session(SessionInput(title="请求失败"))
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) VALUES (?,?,?,?,?,?)",
                ("failed-user", session["id"], "user", "没有收到回复", now(), 1),
            )
        log_id = record_model_call(
            provider="openai-compatible", model="test-model", purpose="对话",
            request={"messages": []}, session_id=session["id"],
        )
        finish_model_call(log_id, status="failed", error="模拟失败")

        status = get_session_chat_status(session["id"])
        self.assertEqual(status["status"], "interrupted")
        self.assertEqual(status["error"], "模拟失败")

    def test_create_list_and_open_session(self) -> None:
        session = create_session(SessionInput(title="旅行计划"))
        sessions = list_sessions()
        messages = list_messages(session["id"])

        self.assertEqual(sessions[0]["id"], session["id"])
        self.assertEqual(messages, [])

    def test_new_session_uses_configured_default_mode(self) -> None:
        with connect() as db:
            db.execute("UPDATE settings SET value='manager' WHERE key='default_mode'")

        session = create_session(SessionInput(title="训练安排"))

        self.assertEqual(session["mode"], "manager")

    def test_session_mode_can_be_changed_and_is_returned_in_session_lists(self) -> None:
        session = create_session()

        changed = set_session_mode(session["id"], SessionModeInput(mode="manager"))

        self.assertEqual(changed["mode"], "manager")
        self.assertEqual(list_sessions()[0]["mode"], "manager")

    def test_repeated_new_session_reuses_the_empty_conversation(self) -> None:
        first = create_session()
        second = create_session()

        self.assertEqual(second["id"], first["id"])
        self.assertEqual(len(list_sessions()), 1)

    def test_new_session_after_a_message_creates_a_fresh_conversation(self) -> None:
        first = create_session()
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at) VALUES (?,?,?,?,?)",
                ("message-1", first["id"], "user", "你好", now()),
            )

        second = create_session()

        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(len(list_sessions()), 2)

    def test_native_session_can_be_renamed(self) -> None:
        session = create_session(SessionInput(title="旧标题"))

        renamed = rename_session(session["id"], SessionTitleInput(title="  新标题  "))

        self.assertEqual(renamed["title"], "新标题")
        self.assertEqual(list_sessions()[0]["title"], "新标题")

    def test_session_rename_rejects_blank_title(self) -> None:
        session = create_session(SessionInput(title="原名"))

        with self.assertRaises(HTTPException) as context:
            rename_session(session["id"], SessionTitleInput(title="   "))

        self.assertEqual(context.exception.status_code, 422)

    def test_native_session_rename_rejects_imported_session(self) -> None:
        with connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin) VALUES (?,?,?,?, 'imported')",
                ("imported-session", "导入会话", now(), now()),
            )

        with self.assertRaises(HTTPException) as context:
            rename_session("imported-session", SessionTitleInput(title="改名"))

        self.assertEqual(context.exception.status_code, 403)

    def test_native_session_delete_removes_session_local_data_and_marks_memory_source(self) -> None:
        session = create_session(SessionInput(title="要删除的会话"))
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) VALUES (?,?,?,?,?,?)",
                ("delete-user", session["id"], "user", "这句话会被删除", now(), 1),
            )
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,sequence) VALUES (?,?,?,?,?,?)",
                ("delete-assistant", session["id"], "assistant", "这条回复也会被删除", now(), 2),
            )
            db.execute("INSERT INTO messages_fts(message_id,content) VALUES (?,?)", ("delete-user", "这句话会被删除"))
            db.execute("INSERT INTO messages_fts(message_id,content) VALUES (?,?)", ("delete-assistant", "这条回复也会被删除"))
            db.execute(
                "INSERT INTO session_context_summaries(session_id,summary,through_sequence,updated_at) VALUES (?,?,?,?)",
                (session["id"], "摘要", 2, now()),
            )
            db.execute(
                "INSERT INTO memory_suggestions(id,session_id,message_id,content,memory_type,evidence,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("delete-suggestion", session["id"], "delete-user", "候选记忆", "semantic", "这句话会被删除", now(), now()),
            )
            db.execute(
                "INSERT INTO provider_session_state(session_id,provider_id,state_key,state_value) VALUES (?,?,?,?)",
                (session["id"], "openai-compatible", "memory_injection_fingerprint", "fingerprint"),
            )
            db.execute(
                "INSERT INTO external_materials(id,session_id,source_url,title,content,content_type,coverage,status,fetched_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                ("delete-material", session["id"], "https://example.com", "材料", "材料内容", "text", "完整", "ready", now()),
            )
            db.execute(
                "INSERT INTO memories(id,content,memory_type,created_at,updated_at,source_refs) VALUES (?,?,?,?,?,?)",
                (
                    "kept-memory", "用户确认过的长期记忆", "semantic", now(), now(),
                    json.dumps([{"kind": "conversation", "session_id": session["id"], "message_id": "delete-user"}], ensure_ascii=False),
                ),
            )
        record_model_call(
            provider="openai-compatible", model="test-model", purpose="对话",
            request={"messages": [{"role": "user", "content": "这句话会被删除"}]}, session_id=session["id"],
        )

        result = delete_session(session["id"])

        self.assertTrue(result["deleted"])
        with connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE id=?", (session["id"],)).fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM messages WHERE session_id=?", (session["id"],)).fetchone()[0], 0)
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM messages_fts WHERE message_id IN ('delete-user','delete-assistant')").fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM session_context_summaries WHERE session_id=?", (session["id"],)).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM memory_suggestions WHERE session_id=?", (session["id"],)).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM provider_session_state WHERE session_id=?", (session["id"],)).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM external_materials WHERE session_id=?", (session["id"],)).fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM model_call_logs WHERE session_id=?", (session["id"],)).fetchone()[0],
                0,
            )
            memory = db.execute("SELECT source_refs FROM memories WHERE id='kept-memory'").fetchone()
        self.assertIsNotNone(memory)
        refs = json.loads(memory["source_refs"])
        self.assertTrue(refs[0]["source_deleted"])

    def test_native_session_delete_rejects_imported_session(self) -> None:
        with connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin) VALUES (?,?,?,?, 'imported')",
                ("imported-session", "导入会话", now(), now()),
            )

        with self.assertRaises(HTTPException) as context:
            delete_session("imported-session")

        self.assertEqual(context.exception.status_code, 403)
        with connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE id='imported-session'").fetchone()[0], 1)
