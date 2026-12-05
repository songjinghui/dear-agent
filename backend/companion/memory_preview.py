"""Local preview endpoint for exact sensitive-memory approvals."""

from .common import HTTPException, app, connect, read_settings
from .chat_inputs import MemoryPreviewInput
from .chat_retrieval import retrieval_query
from .context_store import get_session_summary
from .memory_context import memory_fingerprint, select_memories_for_context
from .memory_routes import search_relevant_memories


def preview_sensitive_memories_impl(
    payload: MemoryPreviewInput, *, settings_reader=read_settings,
    summary_reader=get_session_summary, query_builder=retrieval_query,
    memory_search=search_relevant_memories, memory_selector=select_memories_for_context,
    fingerprint=memory_fingerprint,
) -> dict:
    with connect() as db:
        session = db.execute("SELECT id, origin FROM sessions WHERE id=?", (payload.session_id,)).fetchone()
        if not session:
            raise HTTPException(404, "对话不存在")
        if session["origin"] not in {"native", "continued"}:
            raise HTTPException(403, "请先选择「继续此会话」再发送消息")

    settings = settings_reader()
    if not settings["use_memories_in_cloud"] or settings.get("allow_sensitive_memories"):
        return {"memories": []}
    summary_record = summary_reader(payload.session_id)
    with connect() as db:
        history = db.execute(
            "SELECT role,content FROM messages WHERE session_id=? AND sequence>? ORDER BY sequence DESC LIMIT 4",
            (payload.session_id, summary_record["through_sequence"]),
        ).fetchall()
    memory_query = query_builder(payload.content, [dict(row) for row in reversed(history)])
    if not memory_query:
        return {"memories": []}
    candidates = memory_search(
        memory_query, limit=12, vector_search=settings["use_vector_memory_search"],
        permission_revision=settings.get("memory_permission_revision", "initial"),
    )
    selected = memory_selector(memory_query, candidates, limit=4, allow_sensitive=True)
    return {
        "memories": [
            {"id": item["id"], "content": item["content"], "fingerprint": fingerprint(item["content"])}
            for item in selected if item.get("sensitivity") == "sensitive"
        ]
    }


@app.post("/api/chat/memory-preview")
def preview_sensitive_memories(payload: MemoryPreviewInput) -> dict:
    return preview_sensitive_memories_impl(
        payload, settings_reader=read_settings, summary_reader=get_session_summary,
        query_builder=retrieval_query, memory_search=search_relevant_memories,
        memory_selector=select_memories_for_context, fingerprint=memory_fingerprint,
    )
