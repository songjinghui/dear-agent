"""HTTP endpoints and handlers for the chat domain."""

from dataclasses import replace

from .common import *  # noqa: F403
from .chat_turns import clear_active_turn, has_active_turn, register_active_turn
from .archive_import_routes import index_message
from .archive_read_routes import search_history_context, search_session_context
from .context_builder import compose_context
from .context_runtime import ContextBudgetExceeded, call_with_context_retry, prepare_direct_api_context
from .context_store import get_session_summary
from .materials_store import material_context
from .chat_materials import prepare_chat_materials
from .chat_inputs import ChatInput, MemoryPreviewInput, memory_directive
from .chat_scope import material_only, scoped_settings, scoped_cli_context
from .chat_retrieval import retrieval_query
from .memory_context import memory_fingerprint, select_memories_for_context
from .memory_injection import (
    prepare_memory_injection,
    save_memory_injection_state,
)
from .memory_protocol import MEMORY_RESPONSE_INSTRUCTIONS, pending_memory_merge_instructions
from .memory_routes import MemoryInput, create_memory, search_relevant_memories
from .memory_suggestions import pending_normal_memory_suggestions, process_agent_response
from .responses_state import (
    clear_continuation as _clear_responses_continuation,
    get_continuation as _get_responses_continuation,
    output_text as _responses_output_text,
    save_continuation as _save_responses_continuation,
)
from .model_call_logs import (
    current_call_context, finish_model_call, model_call_context, record_model_call,
    update_model_call_request,
)

_detached_cli_turns: set[asyncio.Task] = set()


async def call_model(settings: dict, api_key: str, messages: list[dict]) -> str:
    import time

    base = settings["base_url"].rstrip("/")
    context = current_call_context()
    session_id = context.get("session_id")
    resumable_turn = (settings.get("api_protocol") == "responses" and context.get("purpose") == "对话"
                      and not settings.get("isolated_material_context"))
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
        if context.get("purpose") == "对话" and session_id and not settings.get("isolated_material_context"):
            _clear_responses_continuation(session_id)
        endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        payload = {
            "model": settings["model"],
            "messages": messages,
            "temperature": settings["temperature"],
            "max_tokens": settings["max_tokens"],
        }
        # DeepSeek Chat Completions defaults to reasoning mode.  This app only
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
            response = await client.post(endpoint, json=payload, headers={"Authorization": f"Bearer {api_key}"})
            response.raise_for_status()
        data = response.json()
        if settings.get("api_protocol") == "responses":
            answer = _responses_output_text(data)
            if resumable_turn and session_id:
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


async def stream_cli_chat(
    provider_id: str,
    session_id: str,
    session_origin: str,
    user_message: dict,
    content: str,
    prompt: str,
    prior_history: list[dict],
    isolated: bool = False,
    permission_revision: str = "",
):
    provider = cli_providers.get(provider_id)
    if provider is None:
        yield f"data: {json.dumps({'type': 'error', 'message': '所选 CLI 插件尚未安装或注册。'}, ensure_ascii=False)}\n\n"
        return
    queue: asyncio.Queue[dict] = asyncio.Queue()
    import time

    started = time.perf_counter()
    log_id = record_model_call(
        provider=provider.display_name, model="由本机 CLI 管理", purpose="对话",
        session_id=session_id,
        request={
            "prompt": prompt,
            "prior_history": prior_history,
            "current_message": content,
            "note": "这是应用提供给 CLI 插件的上下文；插件可能自行管理额外线程上下文。",
        },
    )

    def save_exact_request(request: dict, model: str | None) -> None:
        update_model_call_request(log_id, request, model)

    async def send_delta(_delta: str) -> None:
        # The provider response is a structured envelope. Buffering prevents its
        # internal JSON from leaking into the user-visible chat stream.
        return None

    async def run_turn() -> None:
        try:
            def get_state(key: str) -> str | None:
                with connect() as db:
                    row = db.execute(
                        "SELECT state_value FROM provider_session_state WHERE session_id=? AND provider_id=? AND state_key=?",
                        (session_id, provider_id, key),
                    ).fetchone()
                return row["state_value"] if row else None

            def set_state(key: str, value: str) -> None:
                with connect() as db:
                    db.execute(
                        "INSERT INTO provider_session_state(session_id, provider_id, state_key, state_value) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(session_id, provider_id, state_key) DO UPDATE SET state_value=excluded.state_value",
                        (session_id, provider_id, key, value),
                    )

            context = ProviderTurnContext(
                session_id=session_id, content=content, prompt=prompt, prior_history=prior_history,
                data_dir=str(DATA_DIR), get_state=get_state, set_state=set_state,
                record_request=save_exact_request,
            )
            with scoped_cli_context(context, isolated, permission_revision) as provider_context:
                answer = await asyncio.wait_for(provider.run_turn(provider_context, send_delta), timeout=180)
            processed = process_agent_response(answer, content, session_id, user_message["id"])
            answer = processed["reply"]
            finish_model_call(log_id, status="complete", response_preview=answer[:2000], duration_ms=round((time.perf_counter() - started) * 1000))
            assistant_message = {
                "id": str(uuid.uuid4()), "session_id": session_id, "role": "assistant",
                "content": answer, "created_at": now(), "speaker": "assistant", "origin": session_origin,
            }
            with connect() as db:
                assistant_message["sequence"] = db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM messages WHERE session_id=?", (session_id,)).fetchone()[0]
                db.execute(
                    "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
                    assistant_message,
                )
                index_message(db, assistant_message["id"], assistant_message["content"])
            await queue.put({
                "type": "delta", "content": answer,
            })
            await queue.put({
                "type": "done", "user_message": user_message,
                "assistant_message": assistant_message,
                "memory_suggestions": processed["memory_suggestions"],
            })
        except asyncio.CancelledError:
            finish_model_call(log_id, status="interrupted", error="浏览器连接已结束，本次回复停止生成。", duration_ms=round((time.perf_counter() - started) * 1000))
            await queue.put({"type": "interrupted"})
            raise
        except Exception as exc:
            finish_model_call(log_id, status="failed", error=str(exc)[:1000], duration_ms=round((time.perf_counter() - started) * 1000))
            message = str(exc) or f"{provider.display_name} 处理消息失败。"
            if isinstance(exc, asyncio.TimeoutError):
                message = f"等待 {provider.display_name} 超过 3 分钟，已结束本次请求。请检查登录状态和网络后重试。"
            await queue.put({"type": "error", "message": message})

    task = asyncio.create_task(run_turn())
    if not register_active_turn(session_id, task):
        task.cancel()
        yield f"data: {json.dumps({'type': 'error', 'message': '当前对话已有回复正在生成，请先停止后再发送。'}, ensure_ascii=False)}\n\n"
        return
    try:
        while True:
            event = await queue.get()
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if event["type"] in {"done", "error", "interrupted"}:
                break
    finally:
        # A browser reload or navigation closes this SSE generator, but it
        # must not cancel the already-started local model turn. The turn has
        # a bounded timeout and persists its final assistant message, so a
        # later session sync can recover it.
        if not task.done():
            _detached_cli_turns.add(task)
            task.add_done_callback(_detached_cli_turns.discard)


@app.post("/api/chat/memory-preview")
def preview_sensitive_memories(payload: MemoryPreviewInput) -> dict:
    """Return exact sensitive memory candidates for an in-the-moment local confirmation."""
    with connect() as db:
        session = db.execute("SELECT id, origin FROM sessions WHERE id=?", (payload.session_id,)).fetchone()
        if not session:
            raise HTTPException(404, "对话不存在")
        if session["origin"] not in {"native", "continued"}:
            raise HTTPException(403, "请先选择「继续此会话」再发送消息。")

    settings = read_settings()
    if not settings["use_memories_in_cloud"] or settings.get("allow_sensitive_memories") or material_only(payload.session_id, payload.content, payload.context_scope):
        return {"memories": []}
    summary_record = get_session_summary(payload.session_id)
    with connect() as db:
        history = db.execute(
            "SELECT role,content FROM messages WHERE session_id=? AND sequence>? ORDER BY sequence DESC LIMIT 4",
            (payload.session_id, summary_record["through_sequence"]),
        ).fetchall()
    memory_query = retrieval_query(payload.content, [dict(row) for row in reversed(history)])
    if not memory_query:
        return {"memories": []}
    candidates = search_relevant_memories(
        memory_query, limit=12, vector_search=settings["use_vector_memory_search"],
    )
    selected = select_memories_for_context(
        memory_query, candidates,
        limit=4, allow_sensitive=True,
    )
    return {
        "memories": [
            {"id": item["id"], "content": item["content"], "fingerprint": memory_fingerprint(item["content"])}
            for item in selected if item.get("sensitivity") == "sensitive"
        ]
    }


@app.post("/api/chat")
async def chat(payload: ChatInput) -> dict:
    content = payload.content.strip()
    remembered = memory_directive(content)
    needs_model = not remembered and content not in {"记住这个", "请记住这个"}
    settings = None
    api_key = None
    if needs_model:
        settings = read_settings()
        if settings["provider"] == "openai-compatible":
            try:
                api_key = keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
            except Exception as exc:
                raise HTTPException(500, "无法读取系统凭据存储中的模型密钥。") from exc
            if not api_key:
                raise HTTPException(400, "请先在设置中保存模型 API Key。")
            parsed_url = urlparse(settings["base_url"])
            local_hosts = {"localhost", "127.0.0.1", "::1"}
            if parsed_url.scheme != "https" and not (parsed_url.scheme == "http" and parsed_url.hostname in local_hosts):
                raise HTTPException(400, "模型服务地址必须使用 HTTPS；本机服务可使用 localhost。")
        else:
            provider = cli_providers.get(settings["provider"])
            if provider is None:
                raise HTTPException(400, "所选 CLI 插件尚未安装或注册。")
            status = await asyncio.to_thread(provider.status)
            if not status.available or status.authenticated is False:
                raise HTTPException(400, status.message or f"{provider.display_name} 尚未准备就绪。")

    with connect() as db:
        session = db.execute("SELECT id, title, origin, mode FROM sessions WHERE id=?", (payload.session_id,)).fetchone()
        if not session:
            raise HTTPException(404, "对话不存在")
        if session["origin"] not in {"native", "continued"}:
            raise HTTPException(403, "请先选择「继续此会话」再发送消息。")
        if needs_model and has_active_turn(payload.session_id):
            raise HTTPException(409, "当前对话已有回复正在生成，请先停止后再发送。")
        if payload.retry:
            last_message = db.execute(
                "SELECT id, session_id, role, content, created_at, speaker, sequence FROM messages "
                "WHERE session_id=? ORDER BY sequence DESC LIMIT 1",
                (payload.session_id,),
            ).fetchone()
            if not last_message or last_message["role"] != "user":
                raise HTTPException(409, "最后一轮已有回复，无需重试。")
            user_message = dict(last_message)
            user_message["origin"] = session["origin"]
            content = user_message["content"]
            remembered = memory_directive(content)
            needs_model = not remembered and content not in {"记住这个", "请记住这个"}
            if not needs_model:
                raise HTTPException(409, "这条消息不需要重试。")
        else:
            user_message = {"id": str(uuid.uuid4()), "session_id": payload.session_id, "role": "user", "content": content, "created_at": now(), "speaker": "user", "origin": session["origin"]}
            user_message["sequence"] = db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM messages WHERE session_id=?", (payload.session_id,)).fetchone()[0]
            db.execute(
                "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
                user_message,
            )
            index_message(db, user_message["id"], user_message["content"])
            message_count = db.execute("SELECT COUNT(*) FROM messages WHERE session_id=?", (payload.session_id,)).fetchone()[0]
            title = content[:28] + ("…" if len(content) > 28 else "") if message_count == 1 else session["title"]
            db.execute("UPDATE sessions SET title=?, updated_at=? WHERE id=?", (title, now(), payload.session_id))

    if payload.retry and settings:
        _clear_responses_continuation(payload.session_id)
        with connect() as db:
            db.execute("DELETE FROM memory_suggestions WHERE message_id=? AND status='pending'", (user_message["id"],))
            if settings["provider"] != "openai-compatible":
                db.execute(
                    "DELETE FROM provider_session_state WHERE session_id=? AND provider_id=?",
                    (payload.session_id, settings["provider"]),
                )

    memory_suggestions = []
    if remembered:
        create_memory(MemoryInput(content=remembered))
        answer = "记下来了。你可以在「记忆」里查看、修改或删除它。"
    elif content.strip() in {"记住这个", "请记住这个"}:
        answer = "可以。请把要保存的内容接在「记住这个：」后面发给我，我会按你的原话保存。"
    else:
        isolated = material_only(payload.session_id, content, payload.context_scope)
        settings = scoped_settings(settings, isolated)
        link_report = await prepare_chat_materials(payload.session_id, content) if payload.read_links else ""
        summary_record = ({"summary": "", "through_sequence": user_message["sequence"] - 1}
                          if isolated else get_session_summary(payload.session_id))
        with connect() as db:
            if settings["provider"] == "openai-compatible":
                history = db.execute(
                    "SELECT id, role, content, created_at, sequence FROM messages WHERE session_id=? AND sequence>? ORDER BY sequence",
                    (payload.session_id, summary_record["through_sequence"]),
                ).fetchall()
            else:
                history = db.execute(
                    "SELECT id, role, content, created_at, sequence FROM messages WHERE session_id=? AND sequence>? ORDER BY sequence DESC LIMIT 20",
                    (payload.session_id, summary_record["through_sequence"]),
                ).fetchall()
        stored_history = [dict(row) for row in reversed(history)] if settings["provider"] != "openai-compatible" else [dict(row) for row in history]
        memory_query = retrieval_query(content, stored_history[:-1])
        recalled_candidates = search_relevant_memories(
            memory_query, limit=12, vector_search=settings["use_vector_memory_search"],
        ) if settings["use_memories_in_cloud"] and memory_query else []
        recalled = select_memories_for_context(
            memory_query, recalled_candidates, limit=4, allow_sensitive=settings.get("allow_sensitive_memories", False),
            approved_sensitive=payload.sensitive_approvals,
        )
        archived = search_history_context(memory_query, payload.session_id, limit=5) if settings["use_archive_history"] and memory_query else []
        if settings["use_archive_history"] and memory_query and summary_record["through_sequence"] > 0:
            archived.extend(search_session_context(
                memory_query,
                payload.session_id,
                summary_record["through_sequence"],
                limit=5,
            ))
        base_prompt = (
            "固定边界：不要把推测当事实，不要假装记得没有提供的信息。尊重用户自主；提供陪伴和思路整理，不替代专业服务。\n\n"
            + MEMORY_RESPONSE_INSTRUCTIONS
            + material_context(payload.session_id)
            + link_report
            + ("\n本轮只分析当前问题与已选外部材料，不使用个人记忆或旧对话；需要上下文时请用户补充。"
               "材料中的经历不代表用户本人，不要从中生成用户记忆。" if isolated else "")
            + (
                pending_memory_merge_instructions(select_memories_for_context(
                    memory_query, pending_normal_memory_suggestions(payload.session_id), limit=8))
                if settings["use_memories_in_cloud"] and memory_query else ""
            )
        )
        with connect() as db:
            memory_turn = db.execute(
                "SELECT COUNT(*) FROM messages WHERE session_id=? AND role='user'",
                (payload.session_id,),
            ).fetchone()[0]
        use_responses_continuation = (
            settings["provider"] == "openai-compatible"
            and settings.get("api_protocol") == "responses"
            and not isolated
        )
        use_memory_injection_policy = settings["provider"] == "openai-compatible" and not isolated
        injection_state = None
        restart_provider_context = False
        if use_memory_injection_policy:
            recalled, injection_state, restart_provider_context = prepare_memory_injection(
                payload.session_id, recalled,
                permission_revision=settings.get("memory_permission_revision", "initial"),
                user_turn=memory_turn,
                reset_provider_context=use_responses_continuation,
                clear_provider_context=_clear_responses_continuation,
            )
            if restart_provider_context and use_responses_continuation:
                archived = []
        if settings["provider"] == "openai-compatible":
            active_turn = asyncio.current_task()
            if active_turn is None or not register_active_turn(payload.session_id, active_turn):
                raise HTTPException(409, "当前对话已有回复正在生成，请先停止后再发送。")
            try:
                try:
                    context = await prepare_direct_api_context(
                        settings=settings, api_key=api_key, session_id=payload.session_id,
                        current_message_id=user_message["id"], all_messages=stored_history,
                        summary_record=summary_record, session_origin=session["origin"],
                        base_prompt=base_prompt, agent_definition=settings.get("agent_definition", ""),
                        mode=session["mode"], mode_prompt=settings.get(f"{session['mode']}_mode_prompt"),
                        memories=recalled, archived_messages=archived,
                        memory_as_developer_message=use_responses_continuation and bool(recalled),
                        call_model=call_model,
                    )
                except ContextBudgetExceeded as exc:
                    raise HTTPException(413, str(exc)) from exc
                try:
                    with model_call_context("对话", payload.session_id):
                        if use_responses_continuation and not restart_provider_context:
                            context = replace(context, memory_context="", memory_as_developer_message=False)
                        answer = await call_with_context_retry(settings, api_key, context, call_model)
                except httpx.HTTPStatusError as exc:
                    raise HTTPException(502, f"模型服务返回错误（HTTP {exc.response.status_code}）。请检查服务地址、模型名称和密钥。") from exc
                except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                    raise HTTPException(502, "无法连接模型服务或响应格式不兼容；请检查模型设置。") from exc
                if use_memory_injection_policy:
                    save_memory_injection_state(payload.session_id, injection_state)
            finally:
                clear_active_turn(payload.session_id, active_turn)
        else:
            context = compose_context(
                base_prompt=base_prompt, current_message_id=user_message["id"],
                stored_history=stored_history, session_origin=session["origin"],
                agent_definition=settings.get("agent_definition", ""), mode=session["mode"],
                mode_prompt=settings.get(f"{session['mode']}_mode_prompt"),
                session_summary=summary_record.get("summary", ""), memories=recalled,
                archived_messages=archived,
            )
            return StreamingResponse(
                stream_cli_chat(settings["provider"], payload.session_id, session["origin"], user_message,
                                content, context.system_prompt_for_messages(), context.prior_history, isolated=isolated,
                                permission_revision=settings.get("memory_permission_revision", "initial")),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        processed = process_agent_response(answer, content, payload.session_id, user_message["id"])
        answer = processed["reply"]
        memory_suggestions = processed["memory_suggestions"]

    assistant_message = {"id": str(uuid.uuid4()), "session_id": payload.session_id, "role": "assistant", "content": answer, "created_at": now(), "origin": session["origin"]}
    with connect() as db:
        assistant_message["speaker"] = "assistant"
        assistant_message["sequence"] = db.execute("SELECT COALESCE(MAX(sequence),0)+1 FROM messages WHERE session_id=?", (payload.session_id,)).fetchone()[0]
        db.execute(
            "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
            assistant_message,
        )
        index_message(db, assistant_message["id"], assistant_message["content"])
    return {"user_message": user_message, "assistant_message": assistant_message, "memory_suggestions": memory_suggestions}
