import importlib.util
from unittest import TestCase
from unittest.mock import patch, MagicMock


class ReadingTests(TestCase):
    def setUp(self):
        self.assertIsNotNone(importlib.util.find_spec("companion.material_reader"), "public material reader is missing")
        from companion import material_reader, public_fetch
        self.reader, self.fetch = material_reader, public_fetch

    def page(self, html, url="https://example.com/talk", mime="text/html"):
        return self.fetch.Fetched(url, mime, html.encode())

    def test_article_excludes_scripts_navigation_and_hidden_text(self):
        html = '<title>旅行</title><nav>首页</nav><article><h1>旅行建议</h1><p>带水出门。</p><script>bad()</script><p hidden>隐藏内容</p></article><aside>广告</aside>'
        with patch.object(self.reader, "fetch_public", return_value=self.page(html)):
            result = self.reader.read_link("https://example.com/talk")
        self.assertEqual(result["title"], "旅行")
        self.assertIn("带水出门", result["content"])
        for text in ["首页", "bad()", "隐藏内容", "广告"]:
            self.assertNotIn(text, result["content"])
        self.assertIn("未执行", result["coverage"])

    def test_video_without_captions_never_treats_description_or_comments_as_transcript(self):
        html = '<title>电影</title><meta property="og:type" content="video.other"><meta name="description" content="电影简介"><p>评论区假装完整文字稿</p>'
        with patch.object(self.reader, "fetch_public", return_value=self.page(html)):
            result = self.reader.read_link("https://example.com/talk")
        self.assertEqual(result["content_type"], "page_metadata")
        self.assertEqual(result["content"], "电影简介")
        self.assertIn("未取得", result["coverage"])

    def test_public_caption_track_is_followed_and_provenance_retained(self):
        html = '<title>公开演讲</title><video src="/movie.mp4"><track kind="captions" src="/speech.vtt"></video>'
        vtt = 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n演讲内容\n'
        with patch.object(self.reader, "fetch_public", side_effect=[self.page(html), self.page(vtt, "https://example.com/speech.vtt", "text/vtt")]) as request:
            result = self.reader.read_link("https://example.com/talk")
        self.assertEqual(request.call_args.args[0], "https://example.com/speech.vtt")
        self.assertEqual(result["content"], "演讲内容")
        self.assertEqual(result["content_type"], "public_captions")
        self.assertEqual(result["content_source"], "https://example.com/speech.vtt")
        self.assertEqual(result["media_url"], "https://example.com/movie.mp4")

    def test_caption_failure_preserves_metadata_and_reason(self):
        html = '<title>演讲</title><video><track kind="captions" src="/speech.vtt"></video>'
        with patch.object(self.reader, "fetch_public", side_effect=[self.page(html), self.fetch.FetchError("字幕 HTTP 403")]):
            result = self.reader.read_link("https://example.com/talk")
        self.assertEqual(result["content_type"], "page_metadata")
        self.assertIn("403", result["error"])

    def test_private_addresses_and_credentials_are_rejected_before_connect(self):
        for url in ["http://127.0.0.1/", "http://[::1]/", "file:///etc/passwd", "https://user:pass@example.com", "http://169.254.169.254/", "https://example.com:8443/", "http://224.0.0.1/", "http://[ff02::1]/"]:
            with self.subTest(url=url), self.assertRaises(self.fetch.FetchError), patch.object(self.fetch, "_request", return_value=(200, {"content-type": "text/plain"}, b"text")) as request:
                self.fetch.fetch_public(url)
            request.assert_not_called()

    def test_dns_and_redirect_to_private_network_are_blocked(self):
        with patch.object(self.fetch.socket, "getaddrinfo", return_value=[(2, 1, 6, '', ('10.0.0.1', 443))]), self.assertRaises(self.fetch.FetchError):
            self.fetch.fetch_public("https://public-looking.example/")
        with patch.object(self.fetch.socket, "getaddrinfo", return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]), patch.object(self.fetch, "_request", return_value=(302, {"location": "http://127.0.0.1/private"}, b"")) as request:
            with self.assertRaises(self.fetch.FetchError):
                self.fetch.fetch_public("https://example.com/")
            self.assertEqual(request.call_count, 1)

    def test_connection_is_pinned_to_validated_ip_with_original_tls_hostname(self):
        sock = MagicMock()
        with patch.object(self.fetch.socket, "create_connection", return_value=sock) as connect, patch.object(self.fetch.ssl, "create_default_context") as tls:
            conn = self.fetch.PublicConnection("example.com", "93.184.216.34", 443, True)
            conn.connect()
        self.assertEqual(connect.call_args.args[0], ("93.184.216.34", 443))
        tls.return_value.wrap_socket.assert_called_once_with(sock, server_hostname="example.com")

    def test_download_bounds_and_unicode_url_encoding(self):
        from urllib.parse import urlsplit
        response = MagicMock(status=200)
        response.getheaders.return_value = [("content-type", "text/html")]
        response.read.side_effect = [b"12345"]
        with patch.object(self.fetch, "PublicConnection") as connection:
            connection.return_value.getresponse.return_value = response
            with self.assertRaises(self.fetch.FetchError):
                self.fetch._request(urlsplit("https://example.com/"), "example.com", 443, "93.184.216.34", 4)
        response.read.side_effect = [b"ok", b""]
        with patch.object(self.fetch, "PublicConnection") as connection:
            connection.return_value.getresponse.return_value = response
            self.fetch._request(urlsplit("https://example.com/中文?q=文字"), "example.com", 443, "93.184.216.34", 100)
        self.assertEqual(connection.return_value.request.call_args.args[1], "/%E4%B8%AD%E6%96%87?q=%E6%96%87%E5%AD%97")
