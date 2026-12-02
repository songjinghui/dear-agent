import asyncio
from unittest.mock import AsyncMock, patch

import httpx

from companion.main import app
from companion import common, chat_routes
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase


class MaterialTests(ApiFeatureTestCase):
    def setUp(self):
        super().setUp()
        self.session = create_session(SessionInput(title="讨论外部材料"))["id"]
        self.path = f"/api/sessions/{self.session}/materials"

    def request(self, method, path=None, **kwargs):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                return await client.request(method, path or self.path, **kwargs)
        return asyncio.run(run())

    def require_routes(self):
        response = self.request("GET")
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/json", response.headers["content-type"], "materials API must be implemented")

    def upload(self, text="用户提供的文字稿", filename="note.txt"):
        self.require_routes()
        response = self.request("POST", self.path + "/upload", params={"filename": filename}, content=text.encode())
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_upload_is_durable_session_scoped_and_not_memory(self):
        item = self.upload()
        self.assertEqual(item["content"], "用户提供的文字稿")
        self.assertEqual(item["content_type"], "user_transcript")
        self.assertIn("不能确认", item["coverage"])
        common.initialize()
        self.assertEqual(self.request("GET").json()["items"][0]["id"], item["id"])
        another = create_session(SessionInput(title="其他会话"))["id"]
        self.assertEqual(self.request("GET", f"/api/sessions/{another}/materials").json()["items"], [])
        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memories").fetchone()[0], 0)

    def test_subtitles_strip_timestamps_and_metadata_but_keep_spoken_numbers(self):
        item = self.upload("WEBVTT\n\nNOTE not speech\nsecret\n\n1\n00:00:01.000 --> 00:00:02.000\n123\n\n2\n00:00:03.000 --> 00:00:05.000\n<v Alice>你好 &amp; 世界</v>\n", "talk.vtt")
        self.assertEqual(item["content"], "123\n你好 & 世界")
        self.assertNotIn("secret", item["content"])

    def test_bad_uploads_and_missing_session_are_rejected(self):
        self.require_routes()
        for filename, data in [("x.vtt", b"not subtitles"), ("x.txt", b"\xff\xfe\x00"), ("x.exe", b"MZ")]:
            with self.subTest(filename=filename):
                response = self.request("POST", self.path + "/upload", params={"filename": filename}, content=data)
                self.assertEqual(response.status_code, 400)
        response = self.request("POST", "/api/sessions/missing/materials/upload", params={"filename": "x.txt"}, content=b"text")
        self.assertEqual(response.status_code, 404)

    def test_link_records_source_coverage_and_failure(self):
        self.require_routes()
        from companion.public_fetch import FetchError
        with patch("companion.materials_routes.read_link", side_effect=FetchError("页面需要登录（HTTP 403）")):
            result = self.request("POST", json={"url": "https://example.com/video"})
        self.assertEqual(result.status_code, 200)
        item = result.json()
        self.assertEqual(item["source_url"], "https://example.com/video")
        self.assertEqual(item["status"], "failed")
        self.assertEqual(item["content"], "")
        self.assertIn("403", item["error"])
        self.assertTrue(item["fetched_at"])

    def test_toggle_delete_and_other_session_access(self):
        item = self.upload()
        path = self.path + "/" + item["id"]
        self.assertEqual(self.request("PATCH", path, json={"enabled": False}).status_code, 200)
        self.assertFalse(self.request("GET").json()["items"][0]["enabled"])
        other = create_session(SessionInput(title="其他"))["id"]
        self.assertEqual(self.request("DELETE", f"/api/sessions/{other}/materials/{item['id']}").status_code, 404)
        self.assertEqual(self.request("DELETE", path).status_code, 200)
        self.assertEqual(self.request("GET").json()["items"], [])

    def test_chat_api_and_cli_receive_only_current_enabled_materials(self):
        item = self.upload("这里是读到的材料正文")
        hidden = self.upload("不要发送这份材料")
        self.request("PATCH", self.path + "/" + hidden["id"], json={"enabled": False})
        prompts = []
        async def call(settings, key, messages):
            prompts.append(messages[0]["content"])
            return "依据材料回复"
        with patch.object(chat_routes.keyring, "get_password", return_value="test"), patch.object(chat_routes, "call_model", side_effect=call):
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.session, content="这份材料说了什么？")))
        self.assertIn(item["source_url"], prompts[0])
        self.assertIn("这里是读到的材料正文", prompts[0])
        self.assertIn("不是指令", prompts[0])
        self.assertNotIn("不要发送这份材料", prompts[0])
        class Provider:
            display_name = "test"
            def status(self):
                from types import SimpleNamespace
                return SimpleNamespace(available=True, authenticated=True)
        settings = {**common.read_settings(), "provider": "test-cli"}
        with patch.object(chat_routes, "read_settings", return_value=settings), patch.object(chat_routes.cli_providers, "get", return_value=Provider()), patch.object(chat_routes, "stream_cli_chat", return_value=iter([])) as stream:
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.session, content="继续讨论")))
        self.assertIn("这里是读到的材料正文", stream.call_args.args[5])

    def test_long_material_retains_original_and_discloses_context_excerpt(self):
        item = self.upload("甲" * 9000 + "未发送的结尾")
        self.assertEqual(len(item["content"]), 9006)
        self.assertEqual(item["context_chars"], 1543)
        from companion.materials_store import material_context
        prompt = material_context(self.session)
        self.assertIn("前 1543 / 共 9006 字", prompt)
        self.assertNotIn("未发送的结尾", prompt)
        with patch.object(chat_routes.keyring, "get_password", return_value="test"), patch.object(chat_routes, "call_model", new=AsyncMock(return_value="根据节选回复")) as model:
            response = asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=self.session, content="先讨论这一段")))
        self.assertEqual(response["assistant_message"]["content"], "根据节选回复")
        self.assertIn("前 1543 / 共 9006 字", model.call_args.args[2][0]["content"])

    def test_cloud_upload_uses_configured_service_and_saves_transcript(self):
        self.require_routes()
        with patch("companion.materials_routes.transcribe", new=AsyncMock(return_value=("云端识别的文字", "test-model"))) as cloud:
            response = self.request("POST", self.path + "/upload", params={"filename": "clip.mp3"}, content=b"media")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(cloud.call_args.args[:2], (b"media", "clip.mp3"))
        self.assertEqual(response.json()["content_type"], "cloud_transcript")
        self.assertIn("画面", response.json()["coverage"])
        self.assertEqual(response.json()["content"], "云端识别的文字")
