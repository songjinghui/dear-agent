from unittest import TestCase
import asyncio
from unittest.mock import patch

from companion import chat_routes, common
from companion.memory_injection import memory_injection_decision, memory_selection_fingerprint
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase


class MemoryInjectionDecisionTests(TestCase):
    def setUp(self):
        self.first = {"id": "m1", "content": "用户喜欢旅行", "sensitivity": "normal"}

    def test_same_selection_is_not_reinjected_until_tenth_user_turn(self):
        include, state, restart = memory_injection_decision(
            [self.first], permission_revision="grant-1", user_turn=1, previous=None,
        )
        self.assertTrue(include)
        self.assertTrue(restart)
        for turn in range(2, 11):
            include, state, restart = memory_injection_decision(
                [self.first], permission_revision="grant-1", user_turn=turn, previous=state,
            )
            self.assertFalse(include)
            self.assertFalse(restart)
        include, state, restart = memory_injection_decision(
            [self.first], permission_revision="grant-1", user_turn=11, previous=state,
        )
        self.assertTrue(include)
        self.assertTrue(restart)
        self.assertEqual(state["last_injected_turn"], 11)

    def test_changed_content_or_permission_revision_reinjects_immediately(self):
        _, state, _ = memory_injection_decision(
            [self.first], permission_revision="grant-1", user_turn=1, previous=None,
        )
        changed_memory = {**self.first, "content": "用户不再喜欢旅行"}
        include, _, restarted = memory_injection_decision(
            [changed_memory], permission_revision="grant-1", user_turn=2, previous=state,
        )
        self.assertTrue(include)
        self.assertTrue(restarted)
        include, _, restarted = memory_injection_decision(
            [self.first], permission_revision="grant-2", user_turn=2, previous=state,
        )
        self.assertTrue(include)
        self.assertTrue(restarted)

    def test_empty_selection_is_not_injected_and_returns_to_selection_reinjects(self):
        _, state, _ = memory_injection_decision(
            [self.first], permission_revision="grant-1", user_turn=1, previous=None,
        )
        include, state, restarted = memory_injection_decision(
            [], permission_revision="grant-1", user_turn=2, previous=state,
        )
        self.assertFalse(include)
        self.assertTrue(restarted)
        self.assertTrue(memory_injection_decision(
            [self.first], permission_revision="grant-1", user_turn=3, previous=state,
        )[0])

    def test_fingerprint_ignores_non_context_metadata(self):
        changed_metadata = {**self.first, "updated_at": "later", "importance": 5}
        self.assertEqual(
            memory_selection_fingerprint([self.first], "grant-1"),
            memory_selection_fingerprint([changed_metadata], "grant-1"),
        )


class MemoryInjectionChatTests(ApiFeatureTestCase):
    class ResponsesClient:
        def __init__(self, requests):
            self.requests = requests

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, _url, json, **_kwargs):
            self.requests.append(json)
            response_id = f"response-{len(self.requests)}"

            class Response:
                def raise_for_status(self):
                    return None

                def json(self):
                    return {
                        "id": response_id,
                        "conversation": {"id": "conversation-1"},
                        "output_text": '{"reply":"回答","memory_candidates":[]}',
                    }

            return Response()

    def test_responses_reinjects_same_memory_only_on_first_and_eleventh_user_turn(self):
        session_id = create_session(SessionInput(title="记忆注入间隔"))["id"]
        memory = {
            "id": "preference-1", "content": "用户喜欢先讨论旅行计划", "memory_type": "semantic",
            "source": "测试", "confirmation": "confirmed", "sensitivity": "normal",
            "importance": 3, "updated_at": "2026-11-01T00:00:00+00:00", "expires_at": None,
            "source_refs": "[]",
        }
        settings = {
            **common.read_settings(), "provider": "openai-compatible", "api_protocol": "responses",
            "base_url": "https://api.example.com/v1", "model": "test-model",
            "use_memories_in_cloud": True, "allow_sensitive_memories": False,
            "use_archive_history": False, "use_vector_memory_search": False,
            "memory_permission_revision": "permission-1", "context_window_tokens": 8192,
            "max_tokens": 1200,
        }
        requests = []
        selections = iter([[memory], *([[]] * 9), [memory]])
        def select_memory(_query, candidates, **_kwargs):
            return next(selections) if candidates else []

        with patch.object(chat_routes, "read_settings", return_value=settings), \
             patch.object(chat_routes.keyring, "get_password", return_value="test-key"), \
             patch.object(chat_routes, "retrieval_query", return_value="旅行计划"), \
             patch.object(chat_routes, "search_relevant_memories", return_value=[memory]), \
             patch.object(chat_routes, "select_memories_for_context", side_effect=select_memory), \
             patch.object(chat_routes.httpx, "AsyncClient", side_effect=lambda **_: self.ResponsesClient(requests)):
            for turn in range(11):
                asyncio.run(chat_routes.chat(chat_routes.ChatInput(
                    session_id=session_id, content=f"继续聊旅行，第 {turn + 1} 轮",
                )))

        prompts = [str(request) for request in requests]
        injected_turns = [index + 1 for index, prompt in enumerate(prompts) if memory["content"] in prompt]
        self.assertEqual(injected_turns, [1, 11])

    def test_responses_reinjects_when_memory_content_or_permission_changes(self):
        session_id = create_session(SessionInput(title="授权变化"))["id"]
        first = {"id": "m1", "content": "旅行旧偏好", "memory_type": "semantic", "sensitivity": "normal"}
        updated = {**first, "content": "旅行新偏好"}
        settings = {
            **common.read_settings(), "provider": "openai-compatible", "api_protocol": "responses",
            "base_url": "https://api.example.com/v1", "model": "test-model",
            "use_memories_in_cloud": True, "allow_sensitive_memories": False,
            "use_archive_history": False, "use_vector_memory_search": False,
            "memory_permission_revision": "permission-1", "context_window_tokens": 8192,
            "max_tokens": 1200,
        }
        requests = []
        selections = iter([[first], [updated], [updated]])
        def select_memory(_query, candidates, **_kwargs):
            return next(selections) if candidates else []

        with patch.object(chat_routes, "read_settings", side_effect=[settings, settings, {**settings, "memory_permission_revision": "permission-2"}]), \
             patch.object(chat_routes.keyring, "get_password", return_value="test-key"), \
             patch.object(chat_routes, "retrieval_query", return_value="旅行"), \
             patch.object(chat_routes, "search_relevant_memories", return_value=[first, updated]), \
             patch.object(chat_routes, "select_memories_for_context", side_effect=select_memory), \
              patch.object(chat_routes.httpx, "AsyncClient", side_effect=lambda **_: self.ResponsesClient(requests)):
            for content in ("第一轮旅行", "第二轮旅行", "第三轮旅行"):
                asyncio.run(chat_routes.chat(chat_routes.ChatInput(session_id=session_id, content=content)))

        prompts = [str(request) for request in requests]
        self.assertIn(first["content"], prompts[0])
        self.assertNotIn(first["content"], prompts[1])
        self.assertIn(updated["content"], prompts[1])
        self.assertIn(updated["content"], prompts[2])
