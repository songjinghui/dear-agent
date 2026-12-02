import asyncio
import json
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import httpx

from companion import chat_routes, common, materials_store
from companion.context_store import save_session_summary
from companion.memory_context import memory_fingerprint
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase


class MaterialPrivacyTests(ApiFeatureTestCase):
    def setUp(self):
        super().setUp()
        self.sid = create_session(SessionInput(title="privacy"))["id"]
        self.secret = "PERSONAL_MEMORY_SENTINEL"
        self.candidate = {"id": "sensitive", "content": self.secret, "sensitivity": "sensitive", "confirmation": "confirmed"}
        self.settings = {**common.read_settings(), "use_memories_in_cloud": True, "use_archive_history": True,
                         "agent_definition": "PERSONAL_PROFILE_SENTINEL", "chat_mode_prompt": "PERSONAL_PROMPT_SENTINEL"}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(chat_routes, "read_settings", return_value=self.settings))
        self.stack.enter_context(patch.object(chat_routes.keyring, "get_password", return_value="test"))
        self.stack.enter_context(patch.object(common.jieba, "cut", return_value=["shared"]))
        self.search = self.stack.enter_context(patch.object(chat_routes, "search_relevant_memories", return_value=[self.candidate]))
        self.archives = self.stack.enter_context(patch.object(chat_routes, "search_history_context", return_value=[]))
        self.pending = self.stack.enter_context(patch.object(chat_routes, "pending_normal_memory_suggestions", return_value=[]))
        self.stack.enter_context(patch("companion.material_reader.read_link", return_value={"content": "PUBLIC_MATERIAL", "content_type": "page_text"}))

    def seed_history(self, content="PERSONAL_HISTORY_SENTINEL"):
        with common.connect() as db:
            db.execute("INSERT INTO messages(id,session_id,role,content,created_at,sequence) VALUES (?,?,?,?,?,?)",
                       ("old", self.sid, "user", content, common.now(), 1))
        save_session_summary(self.sid, "PERSONAL_SUMMARY_SENTINEL", 0)

    def preview(self, content, **kwargs):
        return chat_routes.preview_sensitive_memories(chat_routes.MemoryPreviewInput(session_id=self.sid, content=content, **kwargs))

    def send(self, content, **kwargs):
        with patch.object(chat_routes, "call_model", new=AsyncMock(return_value='{"reply":"ok","memory_candidates":[]}')) as model:
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.sid, content=content, **kwargs)))
        return model

    def test_link_preview_does_not_search_sensitive_memories_even_without_read_links(self):
        self.assertEqual(self.preview("总结 https://example.com/video")["memories"], [])
        self.search.assert_not_called()

    def test_legacy_video_followup_keeps_dialogue_and_summary(self):
        self.seed_history("请总结 https://www.bilibili.com/video/BV1zwnY6kE5p/")
        self.assertEqual(self.preview("再试试")["memories"], [])
        model = self.send("再试试")
        sent = json.dumps(model.call_args.args[2])
        self.assertIn("PERSONAL_SUMMARY_SENTINEL", sent)
        self.assertIn("BV1zwnY6kE5p", sent)

    def test_failed_disabled_and_uploaded_materials_do_not_cut_dialogue(self):
        self.seed_history()
        for status in ("failed", "ready"):
            with self.subTest(status=status):
                card = materials_store.save_material(self.sid, "upload:captions.txt", {"content": "PUBLIC_MATERIAL", "status": status})
                with common.connect() as db:
                    db.execute("UPDATE external_materials SET enabled=0 WHERE id=?", (card["id"],))
                self.assertEqual(self.preview("总结一下")["memories"], [])
                sent = json.dumps(self.send("总结一下").call_args.args[2])
                self.assertIn("PERSONAL_HISTORY_SENTINEL", sent)
                self.assertIn("PERSONAL_SUMMARY_SENTINEL", sent)

    def test_material_summary_keeps_dialogue_but_does_not_retrieve_personal_records(self):
        self.seed_history()
        model = self.send("总结 https://example.com/video", read_links=True,
                          sensitive_approvals={"sensitive": memory_fingerprint(self.secret)})
        sent = json.dumps(model.call_args.args[2])
        self.assertNotIn(self.secret, sent)
        for preserved in ("PERSONAL_HISTORY_SENTINEL", "PERSONAL_SUMMARY_SENTINEL", "PERSONAL_PROFILE_SENTINEL", "PERSONAL_PROMPT_SENTINEL"):
            self.assertIn(preserved, sent)
        self.assertIn("PUBLIC_MATERIAL", sent)
        self.assertEqual(model.call_count, 1, "must not send personal history for compaction either")
        self.search.assert_not_called()
        self.archives.assert_not_called()
        self.pending.assert_not_called()

    def test_settings_authorize_sensitive_retrieval_without_per_turn_approval(self):
        text = "结合我的情况分析 https://example.com/video"
        self.assertNotIn(self.secret, json.dumps(self.send(text).call_args.args[2]))
        self.settings["allow_sensitive_memories"] = True
        self.assertEqual(self.preview(text)["memories"], [])
        model = self.send(text)
        self.assertIn(self.secret, json.dumps(model.call_args.args[2]))
        self.settings["allow_sensitive_memories"] = False
        self.assertNotIn(self.secret, json.dumps(self.send(text).call_args.args[2]))

    def test_new_topic_after_a_link_uses_relevant_memory_not_old_topic(self):
        self.seed_history("总结 https://example.com/video")
        self.settings["allow_sensitive_memories"] = True
        self.search.return_value = [
            {"id": "old", "content": "烹饪 旧记忆", "sensitivity": "normal"},
            {"id": "current", "content": "旅行 新记忆", "sensitivity": "sensitive"},
            {"id": "private", "content": "旅行 PRIVATE_SENTINEL", "sensitivity": "private"},
        ]
        with patch.object(common.jieba, "cut", side_effect=lambda text: text.split()):
            sent = json.dumps(self.send("旅行").call_args.args[2], ensure_ascii=False)
        self.assertIn("新记忆", sent)
        self.assertNotIn("旧记忆", sent)
        self.assertNotIn("PRIVATE_SENTINEL", sent)

    def test_regular_chat_keeps_existing_preview_and_explicit_material_scope_can_override(self):
        self.assertEqual(len(self.preview("聊聊我的情况")["memories"]), 1)
        self.search.reset_mock()
        self.assertEqual(self.preview("总结粘贴的文字", context_scope="material")["memories"], [])
        self.search.assert_not_called()

    def test_second_point_followup_includes_the_previous_assistant_answer(self):
        self.seed_history("总结 https://example.com/video")
        with common.connect() as db:
            db.execute("INSERT INTO messages(id,session_id,role,content,created_at,sequence) VALUES (?,?,?,?,?,?)",
                       ("answer", self.sid, "assistant", "SECOND_POINT_SENTINEL", common.now(), 2))
        model = self.send("刚才第二点展开说说")
        self.assertIn("SECOND_POINT_SENTINEL", json.dumps(model.call_args.args[2]))
        self.search.assert_not_called()

    def test_default_material_turn_preserves_responses_continuity(self):
        self.settings["api_protocol"] = "responses"
        chat_routes._save_responses_continuation(self.sid, self.settings, {"id": "prior-response"})
        requests = []
        async def post(_client, url, **kwargs):
            requests.append(kwargs["json"])
            return httpx.Response(200, request=httpx.Request("POST", url), json={"id": "next-response", "output_text": "ok"})
        with patch.object(httpx.AsyncClient, "post", new=post):
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.sid, content="https://example.com/a")))
        self.assertEqual(requests[0].get("previous_response_id"), "prior-response")
        self.assertEqual(chat_routes._get_responses_continuation(self.sid, self.settings)[1], "next-response")

    def test_responses_material_turn_never_resumes_private_server_conversation(self):
        self.settings["api_protocol"] = "responses"
        chat_routes._save_responses_continuation(self.sid, self.settings, {"id": "private-response"})
        requests = []
        async def post(_client, url, **kwargs):
            requests.append(kwargs["json"])
            return httpx.Response(200, request=httpx.Request("POST", url), json={"id": "material-response", "output_text": "ok"})
        with patch.object(httpx.AsyncClient, "post", new=post):
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.sid, content="https://example.com/a", context_scope="material")))
        self.assertNotIn("previous_response_id", requests[0])
        self.assertNotIn("conversation", requests[0])
        self.assertEqual(chat_routes._get_responses_continuation(self.sid, self.settings)[1], "private-response")

    def test_cli_material_turn_does_not_resume_or_overwrite_personal_thread(self):
        from companion.providers.base import ProviderStatus
        self.settings["provider"] = "fake-cli"
        with common.connect() as db:
            db.execute("INSERT INTO provider_session_state VALUES (?,?,?,?)", (self.sid, "fake-cli", "thread_id", "private-thread"))
        captured = []
        class Provider:
            display_name = "fake"
            def status(self):
                return ProviderStatus(True, True)
            async def run_turn(self, context, on_delta):
                captured.append((context.session_id, context.get_state("thread_id"), context.prior_history, context.data_dir))
                context.set_state("thread_id", "material-thread")
                return "ok"
        async def run():
            response = await chat_routes.chat(chat_routes.ChatInput(session_id=self.sid, content="https://example.com/a", context_scope="material"))
            return [chunk async for chunk in response.body_iterator]
        with patch.object(chat_routes.cli_providers, "get", return_value=Provider()):
            asyncio.run(run())
        self.assertIsNone(captured[0][1])
        self.assertNotEqual(captured[0][0], self.sid)
        self.assertEqual(captured[0][2], [])
        self.assertNotEqual(captured[0][3], str(chat_routes.DATA_DIR))
        with common.connect() as db:
            self.assertEqual(db.execute("SELECT state_value FROM provider_session_state WHERE session_id=?", (self.sid,)).fetchone()[0], "private-thread")

    def test_stateless_material_request_preserves_existing_personal_continuation(self):
        chat_routes._save_responses_continuation(self.sid, self.settings, {"id": "private-response"})
        async def post(_client, url, **kwargs):
            return httpx.Response(200, request=httpx.Request("POST", url), json={"choices": [{"message": {"content": "ok"}}]})
        with patch.object(httpx.AsyncClient, "post", new=post):
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.sid, content="https://example.com/a", context_scope="material")))
        self.assertEqual(chat_routes._get_responses_continuation(self.sid, self.settings), ("previous_response_id", "private-response"))
