"""Avoid repeating unchanged long-term memories on every chat turn."""

import hashlib
import json

from .common import connect


MEMORY_REFRESH_USER_TURNS = 10


def memory_selection_fingerprint(memories: list[dict], permission_revision: str) -> str:
    selection = [
        {
            "id": str(item.get("id", "")),
            "content": str(item.get("content", "")),
            "sensitivity": str(item.get("sensitivity", "normal")),
        }
        for item in memories
    ]
    serialized = json.dumps(
        {"permission_revision": permission_revision, "memories": selection},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def memory_injection_decision(
    memories: list[dict],
    *,
    permission_revision: str,
    user_turn: int,
    previous: dict | None,
) -> tuple[bool, dict, bool]:
    """Return include flag, next state and whether a provider continuation must restart."""
    fingerprint = memory_selection_fingerprint(memories, permission_revision)
    previous = previous or {}
    changed = fingerprint != previous.get("fingerprint")
    had_previous_selection = previous.get("fingerprint") is not None
    last_injected_turn = previous.get("last_injected_turn")
    try:
        last_injected_turn = int(last_injected_turn)
    except (TypeError, ValueError):
        last_injected_turn = None

    include = bool(memories) and (
        changed
        or last_injected_turn is None
        or user_turn - last_injected_turn >= MEMORY_REFRESH_USER_TURNS
    )
    restart_provider_context = (changed and had_previous_selection) or include
    next_state = {
        "fingerprint": fingerprint,
        "last_injected_turn": user_turn if include else last_injected_turn,
    }
    return include, next_state, restart_provider_context


def load_memory_injection_state(session_id: str) -> dict | None:
    with connect() as db:
        rows = {
            row["state_key"]: row["state_value"]
            for row in db.execute(
                "SELECT state_key,state_value FROM provider_session_state "
                "WHERE session_id=? AND provider_id='openai-compatible' "
                "AND state_key IN ('memory_injection_fingerprint','memory_injection_last_turn')",
                (session_id,),
            )
        }
    if "memory_injection_fingerprint" not in rows:
        return None
    return {
        "fingerprint": rows["memory_injection_fingerprint"],
        "last_injected_turn": rows.get("memory_injection_last_turn"),
    }


def save_memory_injection_state(session_id: str, state: dict) -> None:
    with connect() as db:
        for key, value in (
            ("memory_injection_fingerprint", state["fingerprint"]),
            ("memory_injection_last_turn", str(state["last_injected_turn"] or "")),
        ):
            db.execute(
                "INSERT INTO provider_session_state(session_id,provider_id,state_key,state_value) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session_id,provider_id,state_key) DO UPDATE SET state_value=excluded.state_value",
                (session_id, "openai-compatible", key, value),
            )


def prepare_memory_injection(
    session_id: str,
    memories: list[dict],
    *,
    permission_revision: str,
    user_turn: int,
    reset_provider_context: bool,
    clear_provider_context,
) -> tuple[list[dict], dict, bool]:
    include, state, restart = memory_injection_decision(
        memories,
        permission_revision=permission_revision,
        user_turn=user_turn,
        previous=load_memory_injection_state(session_id),
    )
    if restart and reset_provider_context:
        clear_provider_context(session_id)
    return (memories if include else []), state, restart
