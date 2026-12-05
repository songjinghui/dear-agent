"""Atomic chat completion, authoritative memory commits, and projection outbox."""

from __future__ import annotations

import json
import uuid

from .common import connect, now
from .memory_protocol import parse_agent_response
from .memory_routes import MemoryInput, upsert_memory
from .memory_suggestions import save_memory_suggestions


def _source_ref(session_id: str, message_id: str, quote: str) -> list[dict]:
    return [{"kind": "conversation", "session_id": session_id, "message_id": message_id, "quote": quote}]


def _existing_memory_id(db, content: str) -> str | None:
    row = db.execute(
        "SELECT id FROM memories WHERE status='active' AND confirmation='confirmed' "
        "AND lower(trim(content))=lower(trim(?)) ORDER BY updated_at DESC LIMIT 1",
        (content,),
    ).fetchone()
    return row["id"] if row else None


def _existing_memory(db, content: str) -> dict | None:
    row = db.execute(
        "SELECT id,content,updated_at,status,confirmation FROM memories WHERE status='active' "
        "AND confirmation='confirmed' AND lower(trim(content))=lower(trim(?)) "
        "ORDER BY updated_at DESC LIMIT 1",
        (content,),
    ).fetchone()
    return dict(row) if row else None


def _append_auto_memory(db, operation_id: str, event_index: int, session_id: str,
                        user_message_id: str, candidate: dict, timestamp: str) -> str | None:
    existing_id = _existing_memory_id(db, candidate["content"])
    memory_id = candidate.get("memory_id") or existing_id or str(uuid.uuid4())
    expected_version = candidate.get("expected_memory_updated_at")
    if expected_version:
        current = db.execute(
            "SELECT content,updated_at,status,confirmation FROM memories WHERE id=?", (memory_id,),
        ).fetchone()
        if (not current or current["updated_at"] != expected_version
            or current["content"] != candidate["content"] or current["status"] != "active"
            or current["confirmation"] != "confirmed"):
            return None
    if existing_id and existing_id == memory_id:
        return existing_id
    if db.execute("SELECT 1 FROM memory_tombstones WHERE memory_id=?", (memory_id,)).fetchone():
        return None
    item = upsert_memory(
        memory_id,
        MemoryInput(
            content=candidate["content"], memory_type=candidate["memory_type"],
            importance=candidate["importance"], sensitivity=candidate["sensitivity"],
            expires_at=candidate.get("expires_at"),
        ),
        created_at=timestamp,
        source="明确日常对话（自动保存）",
        source_refs=_source_ref(session_id, user_message_id, candidate["evidence"]),
        db=db,
        projection_operation_id=operation_id,
        projection_event_index=event_index,
    )
    payload = {
        "memory_id": memory_id,
        "content": item["content"],
        "memory_type": item["memory_type"],
        "sensitivity": item["sensitivity"],
        "confirmation": "confirmed",
        "source_refs": json.loads(item["source_refs"]),
        "expires_at": item["expires_at"],
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    db.execute(
        "INSERT INTO memory_events(id,operation_id,memory_id,event_index,event_type,payload_json,created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (str(uuid.uuid4()), operation_id, memory_id, event_index, "assertion_created", serialized, timestamp),
    )
    return memory_id


def _read_committed_operation(operation_id: str, session_origin: str) -> dict | None:
    with connect() as db:
        prior = db.execute(
            "SELECT reply_message_id,plan_json,status FROM memory_operations WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        if not prior or prior["status"] == "prepared" or not prior["reply_message_id"]:
            return None
        saved = db.execute("SELECT * FROM messages WHERE id=?", (prior["reply_message_id"],)).fetchone()
        suggestions = [dict(row) for row in db.execute(
            "SELECT * FROM memory_suggestions WHERE message_id=? AND status='pending' ORDER BY created_at,id",
            (operation_id,),
        )]
    assistant = dict(saved) if saved else {}
    if assistant:
        assistant["origin"] = session_origin
    return {"assistant_message": assistant, "memory_suggestions": suggestions,
            "operation_id": operation_id, "plan_json": prior["plan_json"]}


def _freeze_operation_plan(operation_id: str, user_message: dict, raw_answer: str,
                           explicit_memory: str | None) -> dict:
    with connect() as db:
        prior = db.execute(
            "SELECT plan_json FROM memory_operations WHERE operation_id=?", (operation_id,),
        ).fetchone()
        if prior:
            return json.loads(prior["plan_json"])

    if explicit_memory:
        parsed = {
            "reply": raw_answer, "candidate_overflow": 0,
            "memory_candidates": [{
                "content": explicit_memory, "memory_type": "semantic", "importance": 3,
                "sensitivity": "normal", "evidence": explicit_memory,
                "rationale": "用户明确要求记住", "topic": "", "expires_at": None,
                "merge_with": None, "auto_save": True,
            }],
        }
    else:
        parsed = parse_agent_response(raw_answer, user_message["content"])

    with connect() as db:
        prior = db.execute(
            "SELECT plan_json FROM memory_operations WHERE operation_id=?", (operation_id,),
        ).fetchone()
        if prior:
            return json.loads(prior["plan_json"])
        for candidate in parsed["memory_candidates"]:
            if candidate["auto_save"]:
                existing = _existing_memory(db, candidate["content"])
                candidate["memory_id"] = existing["id"] if existing else str(uuid.uuid4())
                if existing:
                    candidate["expected_memory_updated_at"] = existing["updated_at"]
            else:
                candidate["suggestion_id"] = str(uuid.uuid4())
        planned_memories = [
            candidate["memory_id"] for candidate in parsed["memory_candidates"]
            if candidate["auto_save"]
        ]
        plan = {
            "reply": parsed["reply"], "candidates": parsed["memory_candidates"],
            "candidate_overflow": parsed["candidate_overflow"],
            "created_memory_ids": planned_memories,
            "suggestion_ids": [
                candidate["suggestion_id"] for candidate in parsed["memory_candidates"]
                if not candidate["auto_save"]
            ],
            "explicit_memory": bool(explicit_memory),
        }
        serialized = json.dumps(plan, ensure_ascii=False, sort_keys=True)
        db.execute(
            "INSERT OR IGNORE INTO memory_operations(operation_id,user_message_id,reply_message_id,plan_json,status,created_at) "
            "VALUES (?,?,NULL,?,'prepared',?)",
            (operation_id, operation_id, serialized, now()),
        )
        frozen = db.execute(
            "SELECT plan_json FROM memory_operations WHERE operation_id=?", (operation_id,),
        ).fetchone()
    return json.loads(frozen["plan_json"])


def commit_chat_turn(
    *, session_id: str, session_origin: str, user_message: dict, raw_answer: str,
    index_message, explicit_memory: str | None = None,
) -> dict:
    """Commit reply, frozen plan, authoritative facts, candidates and outbox atomically."""
    operation_id = str(user_message["id"])
    replay = _read_committed_operation(operation_id, session_origin)
    if replay:
        return replay
    plan = _freeze_operation_plan(operation_id, user_message, raw_answer, explicit_memory)
    timestamp = now()
    assistant_message = {
        "id": str(uuid.uuid4()), "session_id": session_id, "role": "assistant",
        "content": plan["reply"], "created_at": timestamp, "speaker": "assistant",
        "origin": session_origin,
    }
    suggestions: list[dict] = []

    with connect() as db:
        db.execute("PRAGMA defer_foreign_keys=ON")
        prior = db.execute(
            "SELECT reply_message_id,plan_json,status FROM memory_operations WHERE operation_id=?",
            (operation_id,),
        ).fetchone()
        if prior and prior["status"] != "prepared" and prior["reply_message_id"]:
            saved = db.execute("SELECT * FROM messages WHERE id=?", (prior["reply_message_id"],)).fetchone()
            if saved:
                assistant_message = dict(saved)
                assistant_message["origin"] = session_origin
            suggestions = [dict(row) for row in db.execute(
                "SELECT * FROM memory_suggestions WHERE message_id=? AND status='pending' ORDER BY created_at,id",
                (operation_id,),
            )]
            return {"assistant_message": assistant_message, "memory_suggestions": suggestions,
                    "operation_id": operation_id, "plan_json": prior["plan_json"]}
        if prior:
            plan = json.loads(prior["plan_json"])
            assistant_message["content"] = plan["reply"]

        assistant_message["sequence"] = db.execute(
            "SELECT COALESCE(MAX(sequence),0)+1 FROM messages WHERE session_id=?", (session_id,),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO messages(id,session_id,role,content,created_at,speaker,sequence) "
            "VALUES (:id,:session_id,:role,:content,:created_at,:speaker,:sequence)",
            assistant_message,
        )
        db.execute(
            "UPDATE memory_operations SET reply_message_id=? WHERE operation_id=? AND status='prepared'",
            (assistant_message["id"], operation_id),
        )

        for index, candidate in enumerate(plan["candidates"]):
            if candidate["auto_save"]:
                _append_auto_memory(db, operation_id, index, session_id, operation_id, candidate, timestamp)

        pending = [item for item in plan["candidates"] if not item["auto_save"]]
        suggestions = save_memory_suggestions(session_id, operation_id, pending, db=db) if pending else []
        plan_json = json.dumps(plan, ensure_ascii=False, sort_keys=True)
        db.execute(
            "UPDATE memory_operations SET plan_json=?,status=? WHERE operation_id=?",
            (plan_json, "candidate_overflow" if plan["candidate_overflow"] else "committed", operation_id),
        )
        index_message(db, assistant_message["id"], assistant_message["content"])

    return {"assistant_message": assistant_message, "memory_suggestions": suggestions,
            "operation_id": operation_id, "plan_json": plan_json}
