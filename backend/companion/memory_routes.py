"""HTTP endpoints and handlers for the memory domain."""

from contextlib import nullcontext

from .common import *  # noqa: F403
from .memory_embeddings import search_vector_memories
from .memory_display_groups import annotate_memory_display_groups
from .memory_permissions import memory_permission_is_current
from .memory_projection import enqueue_memory_projection

def search_relevant_memories(
    query: str, limit: int = 4, *, vector_search: bool = False,
    permission_revision: str | None = None,
) -> list[dict]:
    # Index segmented Chinese words so FTS5 can perform useful lexical matching.
    terms = [token.strip() for token in jieba.cut(query) if re.fullmatch(r"[\w\u3400-\u9fff]+", token.strip())]
    segmented = " OR ".join(f'"{term}"' for term in terms[:12])
    with connect() as db:
        try:
            rows = db.execute(
                "SELECT m.*,bm25(memories_fts) AS _bm25_score FROM memories_fts f JOIN memories m ON m.id=f.memory_id "
                "WHERE memories_fts MATCH ? AND m.status='active' ORDER BY bm25(memories_fts) LIMIT ?",
                (segmented, limit),
            ).fetchall() if segmented else []
        except sqlite3.OperationalError:
            rows = []
        if not rows:
            terms = [t for t in re.findall(r"[\w\u3400-\u9fff]+", query) if len(t) > 1][:5]
            if terms:
                where = " OR ".join("content LIKE ?" for _ in terms)
                rows = db.execute(
                    f"SELECT * FROM memories WHERE status='active' AND ({where}) ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (*[f"%{term}%" for term in terms], limit),
                ).fetchall()
    lexical = [dict(row) for row in rows]
    if not vector_search:
        return lexical
    try:
        vector = (
            search_vector_memories(query, limit, permission_revision=permission_revision)
            if memory_permission_is_current(permission_revision) else []
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        vector = []
    merged = {item["id"]: item for item in lexical}
    for item in vector:
        merged[item["id"]] = {**merged.get(item["id"], {}), **item}
    return list(merged.values())


def iter_memories_for_maintenance(page_size: int = 200):
    """Keyset-page through every active legacy fact, independent of chat top-k."""
    page_size = min(max(int(page_size), 1), 500)
    last_id = ""
    while True:
        with connect() as db:
            rows = db.execute(
                "SELECT * FROM memories WHERE status='active' AND id>? ORDER BY id LIMIT ?",
                (last_id, page_size),
            ).fetchall()
        if not rows:
            return
        for row in rows:
            item = dict(row)
            yield item
            last_id = item["id"]


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _redact_text(value: str | None, contents: set[str]) -> str | None:
    if not value:
        return value
    for content in sorted(contents, key=len, reverse=True):
        if content:
            value = value.replace(content, "[已删除的记忆]")
    return value


def _redact_model_call_logs(db, contents: set[str]) -> None:
    if not contents:
        return
    for log in db.execute(
        "SELECT id,request_json,response_preview,error FROM model_call_logs"
    ).fetchall():
        try:
            request = json.loads(log["request_json"])
        except (TypeError, json.JSONDecodeError):
            request = log["request_json"]
        if isinstance(request, (dict, list)):
            def scrub(value):
                if isinstance(value, str):
                    return _redact_text(value, contents)
                if isinstance(value, dict):
                    return {key: scrub(item) for key, item in value.items()}
                if isinstance(value, list):
                    return [scrub(item) for item in value]
                return value
            request_json = json.dumps(scrub(request), ensure_ascii=False)
        else:
            request_json = _redact_text(request, contents)
        db.execute(
            "UPDATE model_call_logs SET request_json=?,response_preview=?,error=?,updated_at=? WHERE id=?",
            (request_json, _redact_text(log["response_preview"], contents),
             _redact_text(log["error"], contents), now(), log["id"]),
        )


def _redact_memory_operation_plans(db, memory_id: str, suggestion_ids: set[str], contents: set[str]) -> None:
    for operation in db.execute("SELECT operation_id,plan_json FROM memory_operations").fetchall():
        try:
            plan = json.loads(operation["plan_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        if memory_id in plan.get("created_memory_ids", []):
            contents.update(_strings(plan))
            redacted = {
                "reply": plan.get("reply", ""),
                "candidate_overflow": plan.get("candidate_overflow", 0),
                "candidates": [], "created_memory_ids": [], "suggestion_ids": [],
                "explicit_memory": False, "redacted_memory_ids": [memory_id], "redacted": True,
            }
            db.execute(
                "UPDATE memory_operations SET plan_json=? WHERE operation_id=?",
                (json.dumps(redacted, ensure_ascii=False, sort_keys=True), operation["operation_id"]),
            )
            continue
        candidates = plan.get("candidates")
        if not isinstance(candidates, list):
            continue
        removed = [item for item in candidates if item.get("suggestion_id") in suggestion_ids]
        if not removed:
            continue
        contents.update(_strings(removed))
        plan["candidates"] = [item for item in candidates if item.get("suggestion_id") not in suggestion_ids]
        plan["suggestion_ids"] = [item for item in plan.get("suggestion_ids", []) if item not in suggestion_ids]
        plan["redacted_suggestion_ids"] = sorted(set(plan.get("redacted_suggestion_ids", [])) | {
            item["suggestion_id"] for item in removed if item.get("suggestion_id")
        })
        plan["redacted"] = True
        db.execute(
            "UPDATE memory_operations SET plan_json=? WHERE operation_id=?",
            (json.dumps(plan, ensure_ascii=False, sort_keys=True), operation["operation_id"]),
        )


class MemoryInput(BaseModel):
    content: str = Field(min_length=1, max_length=5000)
    memory_type: Literal["episodic", "semantic", "working"] = "semantic"
    importance: int = Field(default=3, ge=1, le=5)
    sensitivity: Literal["normal", "sensitive", "private"] = "normal"
    expires_at: str | None = None
    topic_id: str | None = None


class MemoryStatusInput(BaseModel):
    active: bool


def upsert_memory(
    memory_id: str,
    payload: MemoryInput,
    created_at: str | None = None,
    source: str = "用户明确要求记录",
    source_refs: list[dict] | None = None,
    db=None,
    projection_operation_id: str | None = None,
    projection_event_index: int = 0,
) -> dict:
    timestamp = now()
    item = {
        "id": memory_id,
        "content": payload.content.strip(),
        "memory_type": payload.memory_type,
        "importance": payload.importance,
        "source": source,
        "confirmation": "confirmed",
        "sensitivity": payload.sensitivity,
        "created_at": created_at or timestamp,
        "updated_at": timestamp,
        "expires_at": payload.expires_at,
        "source_refs": json.dumps(source_refs or [], ensure_ascii=False),
        "status": "active",
    }
    with (connect() if db is None else nullcontext(db)) as connection:
        previous = connection.execute(
            "SELECT content,topic_id FROM memories WHERE id=?", (memory_id,),
        ).fetchone()
        if previous and previous["content"] != item["content"]:
            _redact_model_call_logs(connection, {previous["content"]})
        topic_id = (previous["topic_id"] if previous else None) or payload.topic_id or "uncategorized"
        if not connection.execute("SELECT 1 FROM memory_topics WHERE id=?", (topic_id,)).fetchone():
            raise HTTPException(422, "记忆主题不存在。")
        item["topic_id"] = topic_id
        connection.execute(
            "INSERT INTO memories(id,content,memory_type,importance,source,confirmation,sensitivity,created_at,updated_at,expires_at,source_refs,status,topic_id) "
            "VALUES (:id,:content,:memory_type,:importance,:source,:confirmation,:sensitivity,:created_at,:updated_at,:expires_at,:source_refs,:status,:topic_id) "
            "ON CONFLICT(id) DO UPDATE SET content=excluded.content,memory_type=excluded.memory_type,importance=excluded.importance,sensitivity=excluded.sensitivity,updated_at=excluded.updated_at,expires_at=excluded.expires_at,status=excluded.status,topic_id=excluded.topic_id",
            item,
        )
        connection.execute("DELETE FROM memory_embeddings WHERE memory_id=?", (memory_id,))
        try:
            connection.execute("DELETE FROM memories_fts WHERE memory_id=?", (memory_id,))
            connection.execute("INSERT INTO memories_fts(memory_id, content) VALUES (?, ?)", (memory_id, " ".join(jieba.cut(item["content"]))))
        except sqlite3.OperationalError:
            pass
        enqueue_memory_projection(
            connection, memory_id, operation_id=projection_operation_id,
            event_index=projection_event_index,
        )
    return item


@app.get("/api/memories")
def list_memories(q: str = "") -> list[dict]:
    if q.strip():
        return annotate_memory_display_groups(search_relevant_memories(q, limit=100))
    with connect() as db:
        rows = db.execute("SELECT * FROM memories ORDER BY updated_at DESC").fetchall()
    return annotate_memory_display_groups([dict(row) for row in rows])


@app.post("/api/memories")
def create_memory(payload: MemoryInput) -> dict:
    return upsert_memory(str(uuid.uuid4()), payload)


@app.put("/api/memories/{memory_id}")
def edit_memory(memory_id: str, payload: MemoryInput) -> dict:
    with connect() as db:
        row = db.execute("SELECT created_at FROM memories WHERE id=?", (memory_id,)).fetchone()
    if not row:
        raise HTTPException(404, "记忆不存在")
    return upsert_memory(memory_id, payload, row["created_at"])


@app.delete("/api/memories/{memory_id}")
def delete_memory(memory_id: str) -> dict:
    with connect() as db:
        row = db.execute("SELECT content FROM memories WHERE id=?", (memory_id,)).fetchone()
        db.execute("INSERT OR IGNORE INTO memory_tombstones(memory_id,deleted_at) VALUES (?,?)", (memory_id, now()))
        content = row["content"] if row else ""
        cleanup_task_id = enqueue_memory_projection(db, memory_id, force_delete=True)
        contents = {content} if content else set()
        for table in ("memory_outbox", "memory_events"):
            for record in db.execute(
                f"SELECT payload_json FROM {table} WHERE memory_id=?", (memory_id,),
            ).fetchall():
                try:
                    contents.update(_strings(json.loads(record["payload_json"])))
                except (TypeError, json.JSONDecodeError):
                    continue
        suggestions = db.execute(
            "SELECT id,content,evidence,rationale FROM memory_suggestions "
            "WHERE memory_id=? OR lower(trim(content))=lower(trim(?))", (memory_id, content),
        ).fetchall()
        suggestion_ids = {item["id"] for item in suggestions}
        for suggestion in suggestions:
            contents.update(_strings(dict(suggestion)))
        _redact_memory_operation_plans(db, memory_id, suggestion_ids, contents)
        _redact_model_call_logs(db, contents)
        db.execute(
            "UPDATE memory_outbox SET payload_json=json_set(?, '$.projection_version', projection_version) "
            "WHERE memory_id=? AND id!=?",
            (json.dumps({"action": "delete", "memory_id": memory_id}, sort_keys=True), memory_id, cleanup_task_id),
        )
        db.execute(
            "DELETE FROM memory_suggestions WHERE memory_id=? OR lower(trim(content))=lower(trim(?))",
            (memory_id, content),
        )
        db.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        db.execute("DELETE FROM memory_embeddings WHERE memory_id=?", (memory_id,))
        try:
            db.execute("DELETE FROM memories_fts WHERE memory_id=?", (memory_id,))
        except sqlite3.OperationalError:
            pass
    return {"deleted": True}


def set_memory_active(memory_id: str, active: bool) -> dict:
    with connect() as db:
        cursor = db.execute(
            "UPDATE memories SET status=?,updated_at=? WHERE id=?",
            ("active" if active else "inactive", now(), memory_id),
        )
        if not cursor.rowcount:
            raise HTTPException(404, "记忆不存在")
        row = db.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        enqueue_memory_projection(db, memory_id)
    return dict(row)


@app.put("/api/memories/{memory_id}/status")
def set_memory_status_route(memory_id: str, payload: MemoryStatusInput) -> dict:
    return set_memory_active(memory_id, payload.active)
