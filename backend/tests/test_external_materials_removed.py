"""The retired external material feature leaves no routes, inputs or local data behind."""

import hashlib
import importlib.util
from unittest.mock import patch

from companion import common
from companion.chat_inputs import ChatInput
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase

ENDPOINT = "https://speech.example/v1/audio/transcriptions"


def save_retired_data(session_id: str) -> None:
    with common.connect() as db:
        # The schema left behind by the retired implementation.
        db.execute("DROP TABLE IF EXISTS external_materials")
        db.execute(
            "CREATE TABLE external_materials (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, source_url TEXT NOT NULL, "
            "title TEXT NOT NULL, content TEXT NOT NULL, content_type TEXT NOT NULL, coverage TEXT NOT NULL, "
            "content_source TEXT NOT NULL DEFAULT '', media_url TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, "
            "error TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1, fetched_at TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO external_materials(id,session_id,source_url,title,content,content_type,coverage,status,fetched_at) "
            "VALUES ('old-card', ?, 'https://example.com', '旧资料卡', '旧资料卡内容', 'page_text', '完整', 'ready', '2026-01-01')",
            (session_id,),
        )
        for key, value in {"transcription_endpoint": ENDPOINT, "transcription_model": "speech-1"}.items():
            db.execute("INSERT INTO settings(key,value) VALUES (?,?)", (key, value))


def saved_transcription_settings() -> dict:
    with common.connect() as db:
        return dict(db.execute("SELECT key,value FROM settings WHERE key LIKE 'transcription_%'").fetchall())


class ExternalMaterialsRemovedTests(ApiFeatureTestCase):
    def test_material_modules_routes_and_inputs_are_gone(self):
        for name in ("materials_routes", "material_transcription", "material_reader", "chat_materials",
                     "materials_store", "material_text", "bilibili_material", "public_fetch"):
            self.assertIsNone(importlib.util.find_spec(f"companion.{name}"), name)
        paths = {getattr(route, "path", "") for route in common.app.routes}
        self.assertEqual([path for path in paths if "material" in path], [])
        self.assertEqual({"read_links", "context_scope"} & set(ChatInput.model_fields), set())

    def test_startup_discards_saved_materials_transcription_settings_and_key(self):
        save_retired_data(create_session(SessionInput(title="旧会话"))["id"])
        with patch("keyring.delete_password") as delete:
            common.initialize()
        account = "material-transcription:" + hashlib.sha256(ENDPOINT.encode()).hexdigest()
        delete.assert_called_once_with(common.KEYRING_SERVICE, account)
        with common.connect() as db:
            tables = {row["name"] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertNotIn("external_materials", tables)
        self.assertEqual(saved_transcription_settings(), {})

    def test_settings_stay_for_a_retry_while_the_key_cannot_be_deleted(self):
        save_retired_data(create_session(SessionInput(title="旧会话"))["id"])
        with patch("keyring.delete_password", side_effect=RuntimeError("凭据库不可用")):
            common.initialize()
        self.assertEqual(saved_transcription_settings(), {"transcription_endpoint": ENDPOINT, "transcription_model": "speech-1"})
