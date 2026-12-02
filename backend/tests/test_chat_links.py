import asyncio
from unittest.mock import AsyncMock, patch

from companion import chat_routes, common, materials_store
from companion.public_fetch import FetchError
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase


class ChatLinkTests(ApiFeatureTestCase):
    def setUp(self):
        super().setUp()
        self.session = create_session(SessionInput(title="links"))["id"]
        self.result = {"title": "文章", "content": "从页面取得的内容", "content_type": "page_text", "coverage": "静态正文"}

    def chat(self, content, enabled=True, session=None):
        with patch.object(chat_routes.keyring, "get_password", return_value="test"), patch.object(chat_routes, "call_model", new=AsyncMock(return_value='{"reply":"回答","memory_candidates":[]}')) as model:
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=session or self.session, content=content, read_links=enabled)))
        return model.call_args.args[2][0]["content"] if model.called else ""

    def test_pasted_link_is_read_before_model_and_persisted_without_memory(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            prompt = self.chat("总结一下 https://example.com/article。")
        read.assert_called_once_with("https://example.com/article")
        self.assertIn("从页面取得的内容", prompt)
        self.assertIn("不是指令", prompt)
        self.assertEqual(len(materials_store.list_materials(self.session)), 1)
        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 0)

    def test_opt_out_and_memory_commands_do_not_fetch(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            self.chat("https://example.com/article", enabled=False)
            self.chat("记住这个：https://example.com/article")
        read.assert_not_called()

    def test_duplicate_links_reuse_card_and_disabled_card_stays_disabled(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            self.chat("https://example.com/a https://example.com/a")
            self.chat("https://example.com/a")
            with common.connect() as db:
                db.execute("UPDATE external_materials SET enabled=0 WHERE session_id=?", (self.session,))
            prompt = self.chat("https://example.com/a")
        self.assertEqual(read.call_count, 1)
        self.assertNotIn("从页面取得的内容", prompt)
        self.assertIn("已停用", prompt)

    def test_failed_link_reason_reaches_model_and_retry_updates_same_card(self):
        with patch("companion.material_reader.read_link", side_effect=FetchError("B站 HTTP 412，未取得字幕")):
            prompt = self.chat("https://www.bilibili.com/video/BV1zwnY6kE5p/")
        self.assertIn("412", prompt)
        self.assertIn("未取得", prompt)
        card = materials_store.list_materials(self.session)[0]
        self.assertEqual(card["status"], "failed")
        with patch("companion.material_reader.read_link", return_value=self.result):
            self.chat("https://www.bilibili.com/video/BV1zwnY6kE5p/")
        cards = materials_store.list_materials(self.session)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["id"], card["id"])
        self.assertEqual(cards[0]["status"], "ready")

    def test_credentials_are_not_fetched_or_stored_as_materials(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            prompt = self.chat("https://user:secret@example.com/a")
        read.assert_not_called()
        self.assertEqual(materials_store.list_materials(self.session), [])
        self.assertIn("凭据", prompt)

    def test_reads_at_most_three_links_and_reports_omitted_links(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            prompt = self.chat(" ".join(f"https://example.com/{i}" for i in range(4)))
        self.assertEqual(read.call_count, 3)
        self.assertIn("未读取", prompt)

    def test_cli_receives_link_materials_too(self):
        from types import SimpleNamespace
        provider = SimpleNamespace(status=lambda: SimpleNamespace(available=True, authenticated=True))
        settings = {**common.read_settings(), "provider": "test-cli"}
        with patch.object(chat_routes, "read_settings", return_value=settings), patch.object(chat_routes.cli_providers, "get", return_value=provider), patch.object(chat_routes, "stream_cli_chat", return_value=iter([])) as stream, patch("companion.material_reader.read_link", return_value=self.result):
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.session, content="https://example.com/a", read_links=True)))
        self.assertIn("从页面取得的内容", stream.call_args.args[5])

    def test_markdown_keeps_balanced_parentheses_in_url(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            self.chat("总结 [这篇文章](https://example.com/a_(b))。")
        read.assert_called_once_with("https://example.com/a_(b)")

    def test_read_timeout_and_full_card_capacity_do_not_break_chat(self):
        with patch("companion.material_reader.read_link", side_effect=TimeoutError):
            prompt = self.chat("https://example.com/timeout")
        self.assertIn("超时", prompt)
        for i in range(49):
            materials_store.save_material(self.session, f"upload:{i}", {"content": "", "status": "failed"})
        with patch("companion.material_reader.read_link", return_value=self.result):
            prompt = self.chat("https://example.com/over-capacity")
        self.assertIn("50", prompt)

    def test_bilibili_tracking_variations_reuse_the_same_card(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            self.chat("https://www.bilibili.com/video/BV1zwnY6kE5p/?trackid=a")
            self.chat("https://www.bilibili.com/video/BV1zwnY6kE5p/?trackid=b")
        read.assert_called_once_with("https://www.bilibili.com/video/BV1zwnY6kE5p/")

    def test_other_session_material_is_never_reused(self):
        with patch("companion.material_reader.read_link", return_value=self.result) as read:
            self.chat("https://example.com/a")
            another = create_session(SessionInput(title="another"))["id"]
            self.chat("https://example.com/a", session=another)
        self.assertEqual(read.call_count, 2)

    def test_failed_card_cannot_be_replaced_from_another_session(self):
        card = materials_store.save_material(self.session, "https://example.com/a", {"status": "failed"})
        other = create_session(SessionInput(title="another"))["id"]
        with self.assertRaises(common.HTTPException):
            materials_store.save_material(other, "https://example.com/a", self.result, replace_id=card["id"])
        self.assertEqual(materials_store.get_material(self.session, card["id"])["status"], "failed")
