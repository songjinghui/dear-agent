from unittest.mock import patch

from companion.archive_import_routes import index_message
from companion.archive_read_routes import search_history_context, search_session_context
from companion import common as common_state
from companion.common import connect
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase


class ContextRetrievalTests(ApiFeatureTestCase):
    def test_archive_retrieval_prioritizes_topic_matches_over_generic_query_words(self) -> None:
        session_id = "archive-search-test"
        with connect() as db:
            db.execute(
                "INSERT INTO sessions(id,title,created_at,updated_at,origin) VALUES (?,?,?,?, 'continued')",
                (session_id, "欧洲旅行", "2026-01-01", "2026-01-01"),
            )
            messages = [
                {
                    "id": f"generic-{sequence}", "session_id": session_id, "role": "user",
                    "content": "再 跟 我 复述 发生 了 什么", "created_at": f"2026-01-01T00:00:{sequence:02d}+00:00",
                    "speaker": "user", "sequence": sequence,
                }
                for sequence in range(1, 9)
            ]
            target = {
                "id": "europe-companion", "session_id": session_id, "role": "user",
                "content": "欧洲 搭子 一起 旅行 时 文化 和 主动性 不合拍", "created_at": "2026-01-02T00:00:00+00:00",
                "speaker": "user", "sequence": 9,
            }
            messages.append(target)
            db.executemany(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) "
                "VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
                messages,
            )
        with connect() as db:
            with patch.object(common_state.jieba, "cut", side_effect=lambda text: text.split()):
                for message in messages:
                    index_message(db, message["id"], message["content"])

        with patch.object(common_state.jieba, "cut", side_effect=lambda text: text.split()):
            results = search_history_context(
                "再 跟 我 复述 一下 欧洲 搭子 发生 了 什么", "current-session", limit=5,
            )

        matched = [item for item in results if item["matched"]]
        self.assertTrue(matched)
        self.assertEqual(matched[0]["id"], "europe-companion")
        self.assertEqual(results[0]["id"], "europe-companion")

    def test_session_retrieval_returns_relevant_raw_message_with_source(self) -> None:
        session = create_session(SessionInput(title="预算讨论"))
        message = {
            "id": "old-budget", "session_id": session["id"], "role": "user",
            "content": "我的搬家预算是十万元。", "created_at": "2026-01-01T00:00:00+00:00",
            "speaker": "user", "sequence": 1,
        }
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
                message,
            )
        with connect() as db:
            index_message(db, message["id"], message["content"])

        result = search_session_context("搬家预算", session["id"], through_sequence=1)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["id"], "old-budget")
        self.assertEqual(result[0]["title"], "预算讨论")
        self.assertEqual(result[0]["speaker"], "user")
        self.assertEqual(result[0]["sequence"], 1)

    def test_session_retrieval_does_not_repeat_recent_uncompressed_messages(self) -> None:
        session = create_session(SessionInput(title="近期内容"))
        message = {
            "id": "recent", "session_id": session["id"], "role": "user",
            "content": "我的预算是五万元。", "created_at": "2026-01-01T00:00:00+00:00",
            "speaker": "user", "sequence": 5,
        }
        with connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
                message,
            )
        with connect() as db:
            index_message(db, message["id"], message["content"])

        result = search_session_context("预算", session["id"], through_sequence=4)

        self.assertEqual(result, [])
