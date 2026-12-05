from unittest import TestCase
import asyncio
import json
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

    def test_cli_memory_revocation_scrubs_prompt_before_provider_run(self):
        session_id = create_session(SessionInput(title="CLI 记忆撤权"))["id"]
        user_message = {
            "id": "cli-memory-user", "session_id": session_id, "role": "user",
            "content": "继续", "created_at": common.now(), "speaker": "user", "sequence": 1,
        }
        with common.connect() as db:
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) "
                "VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
                user_message,
            )
        secret = "CLI_REVOKED_MEMORY_SENTINEL"

        class FakeProvider:
            display_name = "Fake CLI"

            def __init__(self):
                self.prompt = None

            async def run_turn(self, context, _on_delta):
                self.prompt = context.prompt
                return "已继续。"

        provider = FakeProvider()

        async def collect():
            return [chunk async for chunk in chat_routes.stream_cli_chat(
                "fake-cli", session_id, "native", user_message, "继续",
                f"系统提示\n记忆：{secret}", [], permission_revision="old-grant",
                memory_contents=[secret],
                memory_references=[{
                    "id": "missing-memory", "content": secret, "sensitivity": "normal", "expires_at": None,
                }],
            )]

        with patch.object(chat_routes.cli_providers, "get", return_value=provider):
            events = asyncio.run(collect())

        self.assertIsNotNone(provider.prompt)
        self.assertNotIn(secret, provider.prompt)
        self.assertTrue(any('"type": "done"' in event for event in events), json.dumps(events))

    def test_legacy_exact_sensitive_approval_remains_in_actual_provider_payload(self):
        from companion.memory_context import memory_fingerprint
        from companion.memory_routes import MemoryInput, create_memory

        session_id = create_session(SessionInput(title="旧版单次敏感授权"))["id"]
        secret = "用户正在处理亲密关系中的困难"
        memory = create_memory(MemoryInput(content=secret, memory_type="semantic", sensitivity="sensitive"))
        settings = {
            **common.read_settings(), "provider": "openai-compatible", "api_protocol": "chat_completions",
            "base_url": "https://api.example.com/v1", "model": "test-model",
            "use_memories_in_cloud": True, "allow_sensitive_memories": False,
            "use_archive_history": False, "use_vector_memory_search": False,
            "memory_permission_revision": "legacy-grant",
        }
        with common.connect() as db:
            for key, value in {
                "use_memories_in_cloud": "true", "allow_sensitive_memories": "false",
                "memory_permission_revision": "legacy-grant",
            }.items():
                db.execute(
                    "INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
        requests = []
        approval = {memory["id"]: memory_fingerprint(secret)}

        class ChatClient:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def post(self, _url, json, **_kwargs):
                requests.append(json)

                class Response:
                    def raise_for_status(self):
                        return None

                    def json(self):
                        return {"choices": [{"message": {"content": "已回复。"}}]}

                return Response()

        with patch.object(chat_routes, "read_settings", return_value=settings), \
             patch.object(chat_routes.keyring, "get_password", return_value="test-key"), \
             patch.object(chat_routes, "retrieval_query", return_value="亲密关系 困难"), \
             patch.object(chat_routes, "search_relevant_memories", return_value=[memory]), \
             patch.object(chat_routes.jieba, "cut", side_effect=lambda text: ["亲密关系", "困难"] if text else []), \
             patch.object(chat_routes.httpx, "AsyncClient", side_effect=lambda **_: ChatClient()):
            asyncio.run(chat_routes.chat(chat_routes.ChatInput(
                session_id=session_id, content="继续聊这个话题", sensitive_approvals=approval,
            )))

        self.assertEqual(len(requests), 1)
        self.assertIn(secret, str(requests[0]))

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
             patch.object(chat_routes, "_memory_export_authorized", return_value=True), \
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
             patch.object(chat_routes, "_memory_export_authorized", return_value=True), \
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

    def test_revoked_permission_scrubs_memory_from_actual_http_payload(self):
        memory_text = "用户有一个只应在授权时发送的旅行偏好"
        sent = []

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

            async def post(self, _url, json, **_kwargs):
                sent.append(json)

                class Response:
                    def raise_for_status(self):
                        return None

                    def json(self):
                        return {"choices": [{"message": {"content": "已回复。"}}]}

                return Response()

        settings = {
            "base_url": "https://api.example.com/v1", "model": "test-model",
            "api_protocol": "chat_completions", "temperature": 0.2, "max_tokens": 100,
        }
        revoked = {"memory_permission_revision": "revoked-2", "use_memories_in_cloud": False,
                   "allow_sensitive_memories": False}
        with patch.object(chat_routes, "read_settings", return_value=revoked), \
             patch.object(chat_routes.httpx, "AsyncClient", side_effect=lambda **_: Client()):
            with __import__("companion.model_call_logs", fromlist=["model_call_context"]).model_call_context(
                "对话", "memory-session", memory_permission_revision="grant-1", memory_contents=[memory_text],
            ):
                asyncio.run(chat_routes.call_model(settings, "test-key", [
                    {"role": "system", "content": f"记忆上下文：{memory_text}"},
                    {"role": "user", "content": "继续聊旅行"},
                ]))

        self.assertEqual(len(sent), 1)
        self.assertNotIn(memory_text, str(sent[0]))

    def test_memory_deleted_after_context_build_is_scrubbed_before_http_send(self):
        from companion.memory_routes import MemoryInput, create_memory, delete_memory
        from companion.model_call_logs import get_model_call_log

        memory = create_memory(MemoryInput(content="用户偏好低噪音环境", memory_type="semantic"))
        with common.connect() as db:
            for key, value in {
                "use_memories_in_cloud": "true", "allow_sensitive_memories": "false",
                "memory_permission_revision": "grant-1",
            }.items():
                db.execute(
                    "INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
        sent = []

        class Client:
            async def __aenter__(self):
                delete_memory(memory["id"])
                return self

            async def __aexit__(self, *_args):
                return None

            async def post(self, _url, json, **_kwargs):
                sent.append(json)

                class Response:
                    def raise_for_status(self):
                        return None

                    def json(self):
                        return {"choices": [{"message": {"content": "已回复。"}}]}

                return Response()

        settings = {
            "base_url": "https://api.example.com/v1", "model": "test-model",
            "api_protocol": "chat_completions", "temperature": 0.2, "max_tokens": 100,
        }
        with patch.object(chat_routes.httpx, "AsyncClient", side_effect=lambda **_: Client()):
            with __import__("companion.model_call_logs", fromlist=["model_call_context"]).model_call_context(
                "对话", "memory-session", memory_permission_revision="grant-1",
                memory_contents=[memory["content"]], memory_references=[{
                    "id": memory["id"], "content": memory["content"], "sensitivity": "normal", "expires_at": None,
                }],
            ):
                asyncio.run(chat_routes.call_model(settings, "test-key", [
                    {"role": "system", "content": f"记忆上下文：{memory['content']}"},
                    {"role": "user", "content": "接着聊"},
                ]))

        self.assertEqual(len(sent), 1)
        self.assertNotIn(memory["content"], str(sent[0]))
        logs = __import__("companion.model_call_logs", fromlist=["list_model_call_logs"]).list_model_call_logs()
        detail = get_model_call_log(logs["items"][0]["id"])
        self.assertNotIn(memory["content"], str(detail["request"]))
