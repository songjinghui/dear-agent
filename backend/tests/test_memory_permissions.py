from unittest.mock import patch

from companion import common, chat_routes
from companion.settings_routes import SettingsInput, put_settings
from tests.support import ApiFeatureTestCase


class MemoryPermissionTests(ApiFeatureTestCase):
    def save(self, **changes):
        settings = common.read_settings()
        settings.update(changes)
        with patch.object(common.keyring, "get_password", return_value=None):
            return put_settings(SettingsInput(**settings))

    def test_sensitive_permission_is_opt_in_persistent_and_revocable(self):
        self.assertFalse(common.read_settings().get("allow_sensitive_memories", False))
        self.assertTrue(self.save(use_memories_in_cloud=True, allow_sensitive_memories=True).get("allow_sensitive_memories"))
        common.initialize()
        self.assertTrue(common.read_settings().get("allow_sensitive_memories"))
        self.assertFalse(self.save(allow_sensitive_memories=False)["allow_sensitive_memories"])

    def test_new_destination_does_not_inherit_sensitive_consent(self):
        self.save(use_memories_in_cloud=True, allow_sensitive_memories=True)
        for change in ({"base_url": "https://another.example/v1"}, {"model": "different-model"}, {"api_protocol": "responses"}):
            with self.subTest(change=change):
                self.save(allow_sensitive_memories=True)
                self.assertFalse(self.save(**change).get("allow_sensitive_memories", True))
                self.assertTrue(self.save(allow_sensitive_memories=True).get("allow_sensitive_memories"))

    def test_disabling_total_memory_switch_also_revokes_sensitive_permission(self):
        self.save(use_memories_in_cloud=True, allow_sensitive_memories=True)
        self.assertFalse(self.save(use_memories_in_cloud=False).get("allow_sensitive_memories", True))
        self.assertFalse(self.save(use_memories_in_cloud=True).get("allow_sensitive_memories", True))

    def test_permission_revision_change_purges_cached_memory_embeddings(self):
        self.save(use_memories_in_cloud=True, use_vector_memory_search=True)
        with common.connect() as db:
            db.execute(
                "INSERT INTO memories(id,content,memory_type,importance,source,confirmation,sensitivity,created_at,updated_at) "
                "VALUES ('cached-memory','用户喜欢散步','semantic',3,'test','confirmed','normal','now','now')"
            )
            db.execute(
                "INSERT INTO memory_embeddings(memory_id,model,content_hash,vector_json) VALUES ('cached-memory','m','h','[1]')"
            )

        self.save(use_memories_in_cloud=False)

        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_embeddings").fetchone()[0], 0)

    def test_external_memory_export_requires_current_selected_memory_references(self):
        from companion.memory_permissions import memory_selection_is_current

        self.save(use_memories_in_cloud=True)
        revision = common.read_settings()["memory_permission_revision"]

        self.assertFalse(memory_selection_is_current(revision, []))

    def test_response_continuation_does_not_cross_permission_change(self):
        from companion.session_routes import create_session, SessionInput
        sid = create_session(SessionInput(title="isolated"))["id"]
        settings = self.save(use_memories_in_cloud=True, allow_sensitive_memories=True)
        chat_routes._save_responses_continuation(sid, settings, {"id": "old-sensitive-response"})
        changed = self.save(allow_sensitive_memories=False)
        self.assertIsNone(chat_routes._get_responses_continuation(sid, changed))

    def test_new_explicit_topic_cannot_retrieve_using_an_unrelated_old_summary(self):
        from companion.memory_context import select_memories_for_context
        with patch.object(common.jieba, "cut", side_effect=lambda text: text.split()):
            result = select_memories_for_context("旅行", [{"id": "old", "content": "健康"}], supplemental_context="健康")
        self.assertEqual(result, [])

    def test_cli_revocation_keeps_dialogue_but_uses_new_thread_and_artifact_scope(self):
        from companion.chat_scope import scoped_cli_context
        from companion.providers.base import ProviderTurnContext
        state = {}
        context = ProviderTurnContext("session", "continue", "prompt", [{"role": "user", "content": "history"}],
                                      self.temp_data.name, state.get, state.__setitem__)
        with scoped_cli_context(context, "grant-1") as granted:
            granted.set_state("thread_id", "sensitive-thread")
            old_directory = granted.data_dir
        with scoped_cli_context(context, "grant-1") as same:
            self.assertEqual(same.get_state("thread_id"), "sensitive-thread")
        with scoped_cli_context(context, "revoked-2") as revoked:
            self.assertIsNone(revoked.get_state("thread_id"))
            self.assertEqual(revoked.prior_history, context.prior_history)
            self.assertNotEqual(revoked.data_dir, old_directory)
        self.assertIn("sensitive-thread", state.values(), "old continuation metadata remains recoverable")
