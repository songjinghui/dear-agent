"""OpenAI-compatible HTTP model requests and response handling."""

import asyncio
import httpx
from collections.abc import Callable
from urllib.parse import urlparse

from .chat_memory_privacy import (
    memory_export_authorized as _memory_export_authorized,
    remove_memory_text as _remove_memory_text,
    scrub_memory_messages as _scrub_memory_messages,
)
from .model_call_logs import (
    current_call_context, finish_model_call, record_model_call, update_model_call_request,
)
from .responses_state import (
    clear_continuation as _clear_responses_continuation,
    get_continuation as _get_responses_continuation,
    output_text as _responses_output_text,
    save_continuation as _save_responses_continuation,
)


async def call_model(
    settings: dict,
    api_key: str,
    messages: list[dict],
    *,
    memory_export_authorized: Callable[[dict], bool] | None = None,
) -> str:
    import time

    is_memory_export_authorized = memory_export_authorized or _memory_export_authorized
    base = settings["base_url"].rstrip("/")
    context = current_call_context()
    session_id = context.get("session_id")
    memory_contents = [item for item in context.get("memory_contents", []) if isinstance(item, str) and item]
    memory_was_authorized = bool(memory_contents)
    if memory_was_authorized and not is_memory_export_authorized(context):
        messages = [
            {**item, "content": _remove_memory_text(item.get("content", ""), memory_contents)}
            if item.get("role") in {"system", "developer"} and isinstance(item.get("content"), str) else item
            for item in messages
        ]
        memory_contents = []
        if session_id:
            _clear_responses_continuation(session_id)
    resumable_turn = settings.get("api_protocol") == "responses" and context.get("purpose") == "对话"
    if settings.get("api_protocol") == "responses":
        endpoint = base if base.endswith("/responses") else f"{base}/responses"
        instructions = "\n\n".join(item["content"] for item in messages if item.get("role") == "system")
        api_input = [item for item in messages if item.get("role") != "system"]
        payload = {
            "model": settings["model"],
            "instructions": instructions,
            "input": api_input,
            "temperature": settings["temperature"],
            "max_output_tokens": settings["max_tokens"],
        }
        continuation = _get_responses_continuation(session_id, settings) if resumable_turn and session_id else None
        if continuation:
            payload[continuation[0]] = continuation[1]
            latest_user_message = next((item for item in reversed(api_input) if item.get("role") == "user"), None)
            if latest_user_message:
                payload["input"] = [latest_user_message]
    else:
        if context.get("purpose") == "对话" and session_id:
            _clear_responses_continuation(session_id)
        endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        payload = {
            "model": settings["model"],
            "messages": messages,
            "temperature": settings["temperature"],
            "max_tokens": settings["max_tokens"],
        }
        # DeepSeek Chat Completions defaults to reasoning mode. This app only
        # displays the final content field, so request a conventional final
        # answer rather than allowing an all-reasoning turn to look complete.
        if urlparse(base).hostname == "api.deepseek.com":
            payload["thinking"] = {"type": "disabled"}
    log_id = record_model_call(
        provider="openai-compatible", model=settings["model"],
        purpose=context.get("purpose", "对话"), request=payload,
        session_id=session_id,
    )
    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            if memory_contents and not is_memory_export_authorized(context):
                messages = _scrub_memory_messages(messages, memory_contents)
                if settings.get("api_protocol") == "responses":
                    payload["instructions"] = "\n\n".join(
                        item["content"] for item in messages if item.get("role") == "system"
                    )
                    payload["input"] = [item for item in messages if item.get("role") != "system"]
                    payload.pop("previous_response_id", None)
                    payload.pop("conversation", None)
                else:
                    payload["messages"] = messages
                memory_contents = []
                if session_id:
                    _clear_responses_continuation(session_id)
                update_model_call_request(log_id, payload)
            response = await client.post(endpoint, json=payload, headers={"Authorization": f"Bearer {api_key}"})
            response.raise_for_status()
        data = response.json()
        if settings.get("api_protocol") == "responses":
            answer = _responses_output_text(data)
            if resumable_turn and session_id:
                if memory_was_authorized and not is_memory_export_authorized(context):
                    _clear_responses_continuation(session_id)
                else:
                    _save_responses_continuation(session_id, settings, data)
        else:
            answer = data["choices"][0]["message"].get("content")
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("模型响应中没有可显示的文本。")
            answer = answer.strip()
        finish_model_call(log_id, status="complete", response_preview=str(answer)[:2000], duration_ms=round((time.perf_counter() - started) * 1000))
        return answer
    except asyncio.CancelledError:
        finish_model_call(log_id, status="interrupted", error="浏览器连接已结束，本次回复停止生成。", duration_ms=round((time.perf_counter() - started) * 1000))
        raise
    except Exception as exc:
        error_text = str(exc).replace(api_key, "[已隐藏]") if api_key else str(exc)
        finish_model_call(log_id, status="failed", error=error_text[:1000], duration_ms=round((time.perf_counter() - started) * 1000))
        raise
