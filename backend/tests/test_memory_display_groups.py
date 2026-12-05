from unittest.mock import patch

from companion import common
from companion.memory_routes import MemoryInput, create_memory, list_memories
from tests.support import ApiFeatureTestCase


class MemoryDisplayGroupTests(ApiFeatureTestCase):
    def save_embedding_settings(self, enabled: bool = True) -> None:
        values = {
            "use_vector_memory_search": "true" if enabled else "false",
            "memory_embedding_model": "test-embed",
            "memory_embedding_url": "http://127.0.0.1:11434/api/embed",
        }
        with common.connect() as db:
            db.executemany(
                "INSERT INTO settings(key,value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                values.items(),
            )

    def create(self, content: str, *, topic: str = "friendship", memory_type: str = "semantic", sensitivity: str = "normal") -> dict:
        return create_memory(MemoryInput(
            content=content, topic_id=topic, memory_type=memory_type, sensitivity=sensitivity,
        ))

    def test_semantically_similar_memories_share_a_display_group_without_mutating_sources(self):
        first = self.create("我喜欢安静的咖啡馆")
        paraphrase = self.create("我更偏好安静的咖啡馆")
        unrelated = self.create("我喜欢和朋友深入交流")
        other_topic = self.create("我更偏好安静的咖啡馆", topic="career-learning")
        other_type = self.create("我更偏好安静的咖啡馆", memory_type="episodic")
        self.save_embedding_settings()
        memories = [first, paraphrase, unrelated, other_topic, other_type]
        original_content = {item["id"]: item["content"] for item in memories}
        with common.connect() as db:
            outbox_before = db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0]

        vector_by_text = {
            first["content"]: [1.0, 0.0],
            paraphrase["content"]: [1.0, 0.0],
            unrelated["content"]: [0.0, 1.0],
            other_topic["content"]: [1.0, 0.0],
            other_type["content"]: [1.0, 0.0],
        }
        with patch("companion.memory_display_vectors.embed_texts", side_effect=lambda texts, *_: [vector_by_text[text] for text in texts]):
            grouped = list_memories()

        by_id = {item["id"]: item for item in grouped}
        self.assertEqual(by_id[first["id"]]["display_group_id"], by_id[paraphrase["id"]]["display_group_id"])
        self.assertNotEqual(by_id[first["id"]]["display_group_id"], by_id[unrelated["id"]]["display_group_id"])
        self.assertNotEqual(by_id[first["id"]]["display_group_id"], by_id[other_topic["id"]]["display_group_id"])
        self.assertNotEqual(by_id[first["id"]]["display_group_id"], by_id[other_type["id"]]["display_group_id"])
        self.assertEqual({item["id"]: item["content"] for item in grouped}, original_content)
        with common.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM memory_outbox").fetchone()[0], outbox_before)

    def test_private_and_sensitive_memories_are_not_sent_to_local_embedding(self):
        from companion.memory_display_groups import annotate_memory_display_groups

        normal = self.create("我喜欢安静的咖啡馆")
        normal_two = self.create("我喜欢散步")
        sensitive = self.create("我正在接受治疗", sensitivity="sensitive")
        private = self.create("我不希望外传的经历", sensitivity="private")
        self.save_embedding_settings()
        embedded = []

        def fake_embed(texts, *_):
            embedded.extend(texts)
            return [[1.0, 0.0] if text == normal["content"] else [0.0, 1.0] for text in texts]

        with patch("companion.memory_display_vectors.embed_texts", side_effect=fake_embed):
            grouped = annotate_memory_display_groups([normal, normal_two, sensitive, private])

        self.assertEqual(set(embedded), {normal["content"], normal_two["content"]})
        self.assertEqual(len({item["display_group_id"] for item in grouped}), 4)

    def test_disabled_semantic_grouping_uses_only_exact_normalized_duplicates(self):
        from companion.memory_display_groups import annotate_memory_display_groups

        first = self.create("我喜欢安静的咖啡馆")
        duplicate = self.create("  我喜欢安静的咖啡馆  ")
        different = self.create("我喜欢热闹的咖啡馆")
        self.save_embedding_settings(enabled=False)

        with patch("companion.memory_display_vectors.embed_texts") as embed:
            grouped = annotate_memory_display_groups([first, duplicate, different])

        by_id = {item["id"]: item for item in grouped}
        self.assertEqual(by_id[first["id"]]["display_group_id"], by_id[duplicate["id"]]["display_group_id"])
        self.assertNotEqual(by_id[first["id"]]["display_group_id"], by_id[different["id"]]["display_group_id"])
        embed.assert_not_called()

    def test_conflicting_or_bridge_only_similar_memories_are_not_combined(self):
        from companion.memory_display_groups import annotate_memory_display_groups

        first = self.create("我喜欢安静的咖啡馆")
        conflicting = self.create("我不喜欢安静的咖啡馆")
        middle = self.create("我偏好安静的咖啡馆")
        nearby = self.create("我更偏好安静的咖啡馆")
        self.save_embedding_settings()
        vectors = {
            first["content"]: [1.0, 0.0],
            conflicting["content"]: [1.0, 0.0],
            middle["content"]: [0.906, 0.423],
            nearby["content"]: [0.643, 0.766],
        }

        with patch("companion.memory_display_vectors.embed_texts", side_effect=lambda texts, *_: [vectors[text] for text in texts]):
            grouped = annotate_memory_display_groups([first, conflicting, middle, nearby])

        by_id = {item["id"]: item for item in grouped}
        self.assertNotEqual(by_id[first["id"]]["display_group_id"], by_id[conflicting["id"]]["display_group_id"])
        self.assertNotEqual(by_id[first["id"]]["display_group_id"], by_id[nearby["id"]]["display_group_id"])
