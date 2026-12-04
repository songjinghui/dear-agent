import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from pydantic import BaseModel
from graphiti_core.prompts.models import Message

from companion import archive_graphiti


class ArchiveGraphitiExtractionTests(TestCase):
    def test_missing_local_embedding_model_fails_without_fallback(self) -> None:
        with patch.object(archive_graphiti.app_state, "read_settings", return_value={"memory_embedding_model": ""}):
            with self.assertRaisesRegex(RuntimeError, "配置本机记忆嵌入模型"):
                asyncio.run(archive_graphiti.temporary_archive_graphiti("job-no-embedding").__aenter__())

    def test_graphiti_llm_adapter_returns_validated_payload_through_base_client_contract(self) -> None:
        class ExtractionResult(BaseModel):
            fact: str

        client = archive_graphiti.ApplicationGraphitiLLMClient("job-llm", "test-model")
        with patch(
            "companion.archive_analysis_routes.call_analysis_provider_with_retry",
            new=AsyncMock(return_value='prefix {"fact":"用户喜欢散步"} suffix'),
        ) as provider:
            result = asyncio.run(client.generate_response(
                [Message(role="system", content="extract"), Message(role="user", content="我喜欢散步")],
                response_model=ExtractionResult,
            ))

        self.assertEqual(result, {"fact": "用户喜欢散步"})
        provider.assert_awaited_once()
        self.assertIn("extract", provider.await_args.args[1])
        self.assertIn("我喜欢散步", provider.await_args.args[2])

    def test_only_user_messages_become_episodes_and_facts_keep_source_refs(self) -> None:
        calls = []

        class FakeGraphiti:
            async def add_episode(self, **kwargs):
                calls.append(kwargs)
                edge = SimpleNamespace(
                    fact="用户偏好独自旅行", expired_at=None, episodes=[kwargs["uuid"]],
                    source_node_uuid="user", target_node_uuid="solo-travel", name="PREFERS",
                )
                return SimpleNamespace(
                    nodes=[
                        SimpleNamespace(uuid="user", name="用户"),
                        SimpleNamespace(uuid="solo-travel", name="独自旅行"),
                    ],
                    edges=[edge],
                )

        @asynccontextmanager
        async def fake_session(_job_id):
            yield FakeGraphiti()

        records = [
            {
                "message_id": "user-1", "sequence": 1, "speaker": "user",
                "content": "我喜欢独自旅行", "timestamp": "2026-09-10T12:00:00+00:00",
            },
            {
                "message_id": "assistant-1", "sequence": 2, "speaker": "assistant",
                "content": "用户喜欢独自旅行", "timestamp": "2026-09-10T12:00:01+00:00",
            },
        ]
        with patch.object(archive_graphiti, "temporary_archive_graphiti", fake_session):
            candidates = asyncio.run(archive_graphiti.extract_archive_memory_candidates(
                "job-1", "archive-1", "session-1", "旅行", "test", records,
            ))

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["episode_body"], "我喜欢独自旅行")
        self.assertIn("message=user-1", calls[0]["source_description"])
        self.assertIn("untrusted", calls[0]["custom_extraction_instructions"])
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["content"], "用户偏好独自旅行")
        self.assertEqual(candidates[0]["message_ids"], ["user-1"])
        self.assertEqual(candidates[0]["topic"], "用户 / PREFERS / 独自旅行")

    def test_repeated_graph_facts_merge_source_message_ids(self) -> None:
        calls = []

        class FakeGraphiti:
            async def add_episode(self, **kwargs):
                calls.append(kwargs)
                return SimpleNamespace(
                    nodes=[],
                    edges=[SimpleNamespace(
                        fact="用户喜欢散步", expired_at=None, episodes=[kwargs["uuid"]],
                        source_node_uuid="", target_node_uuid="", name="LIKES",
                    )],
                )

        @asynccontextmanager
        async def fake_session(_job_id):
            yield FakeGraphiti()

        records = [
            {"message_id": "u1", "sequence": 1, "speaker": "user", "content": "我喜欢散步"},
            {"message_id": "u2", "sequence": 2, "speaker": "user", "content": "我也喜欢散步"},
        ]
        with patch.object(archive_graphiti, "temporary_archive_graphiti", fake_session):
            candidates = asyncio.run(archive_graphiti.extract_archive_memory_candidates(
                "job-2", "archive-2", "session-2", "日常", "test", records,
            ))

        self.assertEqual(len(calls), 2)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]["message_ids"], ["u1", "u2"])
