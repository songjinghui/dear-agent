import json
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from companion.archive_memory_extraction import (
    candidate_extraction_batches, extract_archive_memory_candidates, parse_memory_candidates,
)


class ArchiveMemoryExtractionTests(IsolatedAsyncioTestCase):
    async def test_extracts_a_bounded_batch_and_binds_each_item_to_its_exact_message(self) -> None:
        records = [
            {
                "source_key": "user-1:1", "message_id": "user-1", "sequence": 1, "timestamp": "2026-01-01",
                "speaker": "user", "content": "小时候父母要求很多。那天我和爸爸聊天，看到他做了类似的动作。",
            },
            {"source_key": "assistant-1:1", "message_id": "assistant-1", "sequence": 2, "speaker": "assistant", "content": "不要抽取我说的话。"},
            {
                "source_key": "user-2:1", "message_id": "user-2", "sequence": 3, "timestamp": "2026-05-01",
                "speaker": "user", "content": "我正在考虑要不要开始寄生活费。",
            },
        ]
        responses = [
            json.dumps({"candidates": [
                {"source_key": "user-1:1", "message_id": "user-1", "topic": "父母关系", "content": "用户回忆童年时父母要求很多。", "memory_type": "episodic", "evidence_type": "subjective_experience", "sensitivity": "sensitive"},
                {"source_key": "user-1:1", "message_id": "user-1", "topic": "父亲关系", "content": "用户在一次家庭聊天中观察到父亲做出类似动作。", "memory_type": "episodic", "evidence_type": "subjective_experience", "sensitivity": "normal"},
                {"source_key": "user-2:1", "message_id": "user-2", "topic": "父母经济支持", "content": "用户正在考虑是否开始给父母寄生活费。", "memory_type": "working", "evidence_type": "goal", "sensitivity": "sensitive"},
            ]}, ensure_ascii=False),
        ]
        provider = AsyncMock(side_effect=responses)

        candidates = await extract_archive_memory_candidates("job-1", records, provider)

        self.assertEqual(len(candidates), 3)
        self.assertEqual([item["message_ids"] for item in candidates], [["user-1"], ["user-1"], ["user-2"]])
        self.assertEqual([item["memory_type"] for item in candidates], ["episodic", "episodic", "working"])
        self.assertEqual([item["sensitivity"] for item in candidates], ["sensitive", "normal", "sensitive"])
        provider.assert_awaited_once()
        self.assertIn("不同事实、事件、观点、计划不能只因为谈的是同一个人或主题就合成一条", provider.await_args.args[1])
        self.assertIn('"message_id": "user-1"', provider.await_args.args[2])

    def test_candidate_extraction_batches_are_bounded_by_records_and_characters(self) -> None:
        records = [{
            "source_key": f"message-{index}:1", "message_id": f"message-{index}",
            "sequence": index, "speaker": "user", "content": "x" * 1200,
        } for index in range(7)]

        batches = candidate_extraction_batches(records, max_records=3, max_chars=3000)

        self.assertTrue(all(len(batch) <= 3 for batch in batches))
        self.assertTrue(all(sum(len(item["content"]) for item in batch) <= 3000 for batch in batches))
        self.assertEqual([item["message_id"] for batch in batches for item in batch], [f"message-{index}" for index in range(7)])

    def test_invalid_candidate_type_fails_closed_instead_of_silently_discarding_it(self) -> None:
        with self.assertRaisesRegex(ValueError, "性质无效"):
            parse_memory_candidates(json.dumps({"candidates": [{
                "source_key": "source:1", "message_id": "source", "topic": "家庭", "content": "用户提到家庭。", "memory_type": "unknown",
            }]}), [{"source_key": "source:1", "message_id": "source"}])

    def test_missing_sensitivity_defaults_to_sensitive(self) -> None:
        parsed = parse_memory_candidates(json.dumps({"candidates": [{
            "source_key": "source:1", "message_id": "source", "topic": "个人情况",
            "content": "用户描述一项个人情况。", "memory_type": "semantic",
        }]}), [{"source_key": "source:1", "message_id": "source"}])
        self.assertEqual(parsed[0]["sensitivity"], "sensitive")

    def test_candidate_can_bind_one_stable_preference_to_multiple_exact_messages(self) -> None:
        records = [
            {"source_key": "first:1", "message_id": "first"},
            {"source_key": "second:1", "message_id": "second"},
        ]
        raw = json.dumps({"candidates": [{
            "source_keys": ["first:1", "second:1"], "message_ids": ["first", "second"],
            "topic": "沟通偏好", "content": "用户希望得到直接、具体的建议。",
            "memory_type": "semantic", "evidence_type": "preference",
        }]}, ensure_ascii=False)

        candidates = parse_memory_candidates(raw, records)

        self.assertEqual(candidates[0]["source_keys"], ["first:1", "second:1"])
        self.assertEqual(candidates[0]["message_ids"], ["first", "second"])

    def test_merge_target_must_be_a_pending_semantic_candidate(self) -> None:
        raw = json.dumps({"candidates": [{
            "source_key": "new:1", "message_id": "new", "merge_candidate_id": "episodic-id",
            "topic": "沟通偏好", "content": "用户希望得到具体建议。", "memory_type": "semantic",
        }]}, ensure_ascii=False)

        with self.assertRaisesRegex(ValueError, "合并目标无效"):
            parse_memory_candidates(raw, [{"source_key": "new:1", "message_id": "new"}], [{
                "id": "episodic-id", "status": "pending", "memory_type": "episodic",
            }])

    async def test_unknown_source_mapping_is_rejected(self) -> None:
        provider = AsyncMock(return_value=json.dumps({"candidates": [{
            "source_key": "forged:1", "message_id": "forged", "topic": "家庭",
            "content": "无来源内容", "memory_type": "semantic", "sensitivity": "normal",
        }]}))
        records = [{
            "source_key": "real:1", "message_id": "real", "sequence": 1,
            "speaker": "user", "content": "有来源的原文。",
        }]
        with self.assertRaisesRegex(ValueError, "来源映射"):
            await extract_archive_memory_candidates("job", records, provider)

    def test_more_than_eight_atomic_candidates_are_not_truncated(self) -> None:
        candidates = [{
            "source_key": "message:1", "message_id": "message", "topic": f"主题 {index}",
            "content": f"独立记忆 {index}", "memory_type": "episodic",
        } for index in range(12)]
        parsed = parse_memory_candidates(
            json.dumps({"candidates": candidates}, ensure_ascii=False),
            [{"source_key": "message:1", "message_id": "message"}],
        )
        self.assertEqual(len(parsed), 12)
