import asyncio
import json
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from companion import chat_routes
from companion.archive_import_routes import index_message
from companion.common import connect, now
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase


class ChatRetryTests(ApiFeatureTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.session = create_session(SessionInput(title="重试测试"))
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) VALUES (?,?,?,?,?,?,?)",
                ("retry-user", self.session["id"], "user", "请回答", now(), "user", 1),
            )
            index_message(db, "retry-user", "请回答")

    def retry(self, model: AsyncMock):
        with patch.object(chat_routes.keyring, "get_password", return_value="test"), \
             patch.object(chat_routes, "call_model", new=model):
            return asyncio.run(chat_routes.chat(chat_routes.ChatInput(
                session_id=self.session["id"], content="请回答", retry=True,
            )))

    def test_retry_reuses_last_user_message(self) -> None:
        model = AsyncMock(return_value=json.dumps({"reply": "重试成功", "memory_candidates": []}, ensure_ascii=False))

        result = self.retry(model)

        self.assertEqual(result["user_message"]["id"], "retry-user")
        self.assertEqual(result["assistant_message"]["content"], "重试成功")
        self.assertEqual(model.await_count, 1)
        with connect() as db:
            rows = db.execute(
                "SELECT role FROM messages WHERE session_id=? ORDER BY sequence",
                (self.session["id"],),
            ).fetchall()
        self.assertEqual([row["role"] for row in rows], ["user", "assistant"])

    def test_retry_rejects_completed_turn(self) -> None:
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) VALUES (?,?,?,?,?,?,?)",
                ("retry-assistant", self.session["id"], "assistant", "已经回复过", now(), "assistant", 2),
            )

        with self.assertRaises(HTTPException) as context:
            self.retry(AsyncMock(return_value=json.dumps({"reply": "不应调用", "memory_candidates": []})))

        self.assertEqual(context.exception.status_code, 409)

    def test_retry_clears_pending_suggestions_and_responses_continuation(self) -> None:
        with connect() as db:
            db.execute(
                "INSERT INTO memory_suggestions(id,session_id,message_id,content,memory_type,evidence,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("retry-suggestion", self.session["id"], "retry-user", "候选记忆", "semantic", "请回答", now(), now()),
            )
            for key, value in (
                ("responses_continuation_id", "resp-1"),
                ("responses_continuation_kind", "previous_response_id"),
                ("responses_fingerprint", "fingerprint"),
            ):
                db.execute(
                    "INSERT INTO provider_session_state(session_id,provider_id,state_key,state_value) VALUES (?,?,?,?)",
                    (self.session["id"], "openai-compatible", key, value),
                )

        self.retry(AsyncMock(return_value=json.dumps({"reply": "重试成功", "memory_candidates": []})))

        with connect() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM memory_suggestions WHERE id='retry-suggestion'").fetchone()[0],
                0,
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM provider_session_state WHERE session_id=? AND state_key LIKE 'responses_%'",
                    (self.session["id"],),
                ).fetchone()[0],
                0,
            )

    def test_retry_rejects_session_without_user_message(self) -> None:
        empty = create_session(SessionInput(title="空会话"))

        with patch.object(chat_routes.keyring, "get_password", return_value="test"):
            with self.assertRaises(HTTPException) as context:
                asyncio.run(chat_routes.chat(chat_routes.ChatInput(
                    session_id=empty["id"], content="请回答", retry=True,
                )))

        self.assertEqual(context.exception.status_code, 409)
