import json
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs

from companion.material_reader import read_link
from companion.public_fetch import FetchError


class BilibiliMaterialTests(TestCase):
    url = "https://www.bilibili.com/video/BV1zwnY6kE5p/?trackid=tracking&p=2"

    def read(self, *, login=False, subtitles=True, code=0, blocked=False, bad_captions=False, caption_url="//captions.bilibili.com/caption.json"):
        self.requests = []
        def request(parts, hostname, port, address, max_bytes):
            self.requests.append((hostname, parts.path, parse_qs(parts.query)))
            if blocked:
                return 412, {}, b""
            if parts.path == "/x/web-interface/view":
                data = {"title": "视频标题", "desc": "只有简介，不是完整内容", "pages": [{"page": 1, "cid": 11}, {"page": 2, "cid": 22}]}
            elif parts.path == "/x/player/wbi/v2":
                data = {"need_login_subtitle": login, "subtitle": {"subtitles": [{"lan": "ai-zh", "subtitle_url": caption_url}] if subtitles else []}}
            elif parts.path == "/caption.json":
                body = {"body": [{"from": 0, "to": 2, "content": "公开字幕的真实台词"}, {"from": 2, "to": 4, "content": "第二句台词"}]}
                return 200, {"content-type": "application/json"}, b"{}" if bad_captions else json.dumps(body).encode()
            else:
                return 200, {"content-type": "text/html"}, b'<title>video</title><meta name="description" content="description">'
            return 200, {"content-type": "application/json"}, json.dumps({"code": code, "data": data}).encode()
        with patch("companion.public_fetch.socket.getaddrinfo", return_value=[(2, 1, 6, '', ('1.1.1.1', 443))]), patch("companion.public_fetch._request", side_effect=request):
            return read_link(self.url)

    def test_bilibili_subtitle_api_uses_selected_part_and_not_description(self):
        result = self.read()
        self.assertEqual(result["content_type"], "public_captions")
        self.assertEqual(result["content"], "公开字幕的真实台词\n第二句台词")
        self.assertEqual(result["content_source"], "https://captions.bilibili.com/caption.json")
        self.assertIn("第 2", result["coverage"])
        self.assertIn("自动", result["coverage"])
        self.assertIn("画面", result["coverage"])
        self.assertEqual(self.requests[1][2]["cid"], ["22"])
        self.assertNotIn("trackid", self.requests[0][2])

    def test_login_required_is_not_bypassed_and_metadata_is_labelled(self):
        result = self.read(login=True)
        self.assertEqual(result["content_type"], "page_metadata")
        self.assertIn("登录", result["error"])
        self.assertEqual(len(self.requests), 2)
        self.assertNotIn("真实台词", result["content"])

    def test_no_subtitles_and_malformed_captions_preserve_actionable_limits(self):
        for options in ({"subtitles": False}, {"bad_captions": True}):
            with self.subTest(options=options):
                result = self.read(**options)
                self.assertEqual(result["content_type"], "page_metadata")
                self.assertIn("字幕", result["error"])
                self.assertIn("未取得", result["coverage"])

    def test_access_errors_do_not_trigger_bypass_or_fabricate_transcript(self):
        for options in ({"blocked": True}, {"code": -403}):
            with self.subTest(options=options), self.assertRaises(FetchError):
                self.read(**options)
            self.assertEqual(len(self.requests), 1)

    def test_caption_url_cannot_reach_private_network(self):
        result = self.read(caption_url="http://127.0.0.1/private")
        self.assertEqual(result["content_type"], "page_metadata")
        self.assertIn("公网", result["error"])
        self.assertEqual(len(self.requests), 2)

    def test_invalid_part_and_embedded_credentials_never_reach_network(self):
        original = self.url
        for url in (original + "&p=3", original.replace("p=2", "p=0"), original.replace("https://", "https://name:secret@")):
            self.url = url
            with self.assertRaises(FetchError):
                self.read()
            self.assertEqual(self.requests, [])
        self.url = original
