"""Persisted continuation helpers for the OpenAI-compatible Responses API."""

from .common import connect


def fingerprint(settings: dict) -> str:
    return f"{settings['base_url'].rstrip('/')}|{settings['model']}|{settings.get('memory_permission_revision', 'initial')}"


def get_continuation(session_id: str, settings: dict) -> tuple[str, str] | None:
    with connect() as db:
        rows = {
            row["state_key"]: row["state_value"]
            for row in db.execute(
                "SELECT state_key,state_value FROM provider_session_state "
                "WHERE session_id=? AND provider_id='openai-compatible' AND state_key IN (?,?,?)",
                (session_id, "responses_continuation_id", "responses_continuation_kind", "responses_fingerprint"),
            )
        }
    if rows.get("responses_fingerprint") != fingerprint(settings):
        return None
    continuation_id = rows.get("responses_continuation_id")
    kind = rows.get("responses_continuation_kind", "previous_response_id")
    if not continuation_id:
        return None
    return ("conversation" if kind == "conversation" else "previous_response_id", continuation_id)


def clear_continuation(session_id: str) -> None:
    with connect() as db:
        db.execute(
            "DELETE FROM provider_session_state WHERE session_id=? AND provider_id='openai-compatible' "
            "AND state_key LIKE 'responses_%'",
            (session_id,),
        )


def save_continuation(session_id: str, settings: dict, data: dict) -> None:
    conversation = data.get("conversation")
    if isinstance(conversation, dict):
        continuation_id = conversation.get("id")
    else:
        continuation_id = data.get("conversation_id") or (conversation if isinstance(conversation, str) else None)
    kind = "conversation" if isinstance(continuation_id, str) and continuation_id else "previous_response_id"
    if not continuation_id:
        continuation_id = data.get("id")
    if not isinstance(continuation_id, str) or not continuation_id:
        return
    with connect() as db:
        for key, value in (
            ("responses_continuation_id", continuation_id),
            ("responses_continuation_kind", kind),
            ("responses_fingerprint", fingerprint(settings)),
        ):
            db.execute(
                "INSERT INTO provider_session_state(session_id,provider_id,state_key,state_value) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session_id,provider_id,state_key) DO UPDATE SET state_value=excluded.state_value",
                (session_id, "openai-compatible", key, value),
            )


def output_text(data: dict) -> str:
    text = data.get("output_text")
    if isinstance(text, str):
        return text
    pieces = []
    for item in data.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if isinstance(content, dict) and content.get("type") == "output_text":
                value = content.get("text")
                if isinstance(value, str):
                    pieces.append(value)
    if not pieces:
        raise ValueError("Responses API 响应中没有可显示的文本。")
    return "".join(pieces)
