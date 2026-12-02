import asyncio
import importlib.util
from unittest.mock import AsyncMock, patch

import httpx

from tests.support import ApiFeatureTestCase


class TranscriptionTests(ApiFeatureTestCase):
    def setUp(self):
        super().setUp()
        self.assertIsNotNone(importlib.util.find_spec("companion.material_transcription"), "cloud transcription is missing")
        from companion import material_transcription
        self.cloud = material_transcription

    def test_settings_store_credentials_outside_sqlite_and_bind_to_endpoint(self):
        secret = {}
        with patch.object(self.cloud.keyring, "set_password", side_effect=lambda service, account, key: secret.update({account: key})), patch.object(self.cloud.keyring, "get_password", side_effect=lambda service, account: secret.get(account)):
            configured = self.cloud.save_config(self.cloud.TranscriptionConfig(endpoint="https://speech.example/v1/audio/transcriptions", model="speech-1", api_key="secret-test-key"))
            self.assertTrue(configured["has_api_key"])
            self.assertNotIn("secret-test-key", str(configured))
            with self.cloud.connect() as db:
                self.assertNotIn("secret-test-key", str([tuple(row) for row in db.execute("SELECT * FROM settings")]))
            changed = self.cloud.save_config(self.cloud.TranscriptionConfig(endpoint="https://other.example/transcribe", model="speech-2"))
            self.assertFalse(changed["has_api_key"])

    def test_cloud_protocol_uploads_file_and_never_follows_redirect_with_key(self):
        request = httpx.Request("POST", "https://speech.example/transcribe")
        response = httpx.Response(200, json={"text": "云端文字稿"}, request=request)
        with patch.object(self.cloud, "get_config", return_value={"endpoint": str(request.url), "model": "speech", "has_api_key": True}), patch.object(self.cloud.keyring, "get_password", return_value="secret"), patch.object(self.cloud.httpx.AsyncClient, "post", new=AsyncMock(return_value=response)) as post:
            text, model = asyncio.run(self.cloud.transcribe(b"audio", "clip.mp3"))
        self.assertEqual((text, model), ("云端文字稿", "speech"))
        self.assertEqual(post.call_args.kwargs["files"]["file"][1], b"audio")
        self.assertEqual(post.call_args.kwargs["data"]["response_format"], "json")
        self.assertFalse(post.call_args.kwargs["follow_redirects"])
        with self.cloud.connect() as db:
            record = db.execute("SELECT * FROM model_call_logs WHERE purpose='外部材料音轨转写'").fetchone()
        self.assertIsNotNone(record)
        self.assertEqual(record["status"], "complete")
        self.assertIn("clip.mp3", record["request_json"])
        self.assertNotIn("secret", record["request_json"])

    def test_missing_config_and_service_error_are_actionable_without_echoing_secret(self):
        with self.assertRaises(self.cloud.HTTPException) as error:
            asyncio.run(self.cloud.transcribe(b"audio", "clip.mp3"))
        self.assertIn("配置", error.exception.detail)
        response = httpx.Response(401, text="server echoed secret", request=httpx.Request("POST", "https://speech.example"))
        with patch.object(self.cloud, "get_config", return_value={"endpoint": "https://speech.example", "model": "speech", "has_api_key": True}), patch.object(self.cloud.keyring, "get_password", return_value="secret"), patch.object(self.cloud.httpx.AsyncClient, "post", new=AsyncMock(return_value=response)):
            with self.assertRaises(self.cloud.HTTPException) as error:
                asyncio.run(self.cloud.transcribe(b"audio", "clip.mp3"))
        self.assertIn("401", error.exception.detail)
        self.assertNotIn("secret", error.exception.detail)
        with self.cloud.connect() as db:
            record = db.execute("SELECT status FROM model_call_logs WHERE purpose='外部材料音轨转写'").fetchone()
        self.assertIsNotNone(record)
        self.assertEqual(record[0], "failed")
