"""Local Ollama embeddings used to broaden memory recall beyond exact keywords."""

from __future__ import annotations

import hashlib
import json
import math
from urllib.parse import urlparse

import httpx

from .common import connect, now
from .memory_permissions import memory_permission_is_current


MIN_VECTOR_SIMILARITY = 0.35


def is_local_embedding_url(value: str) -> bool:
    parsed = urlparse(value)
    return (
        parsed.scheme in {"http", "https"}
        and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        and parsed.path.rstrip("/") == "/api/embed"
        and not parsed.username
        and not parsed.password
    )


def embed_texts(texts: list[str], model: str, endpoint: str) -> list[list[float]]:
    """Create embeddings through a local Ollama endpoint; never call a cloud host."""
    if not texts:
        return []
    if not is_local_embedding_url(endpoint):
        raise ValueError("记忆嵌入服务必须是本机 Ollama /api/embed 地址。")
    response = httpx.post(endpoint, json={"model": model, "input": texts}, timeout=30)
    response.raise_for_status()
    payload = response.json()
    embeddings = payload.get("embeddings")
    if not isinstance(embeddings, list) or len(embeddings) != len(texts):
        raise ValueError("本机嵌入服务返回的向量数量不匹配。")
    vectors: list[list[float]] = []
    for vector in embeddings:
        if not isinstance(vector, list) or not vector:
            raise ValueError("本机嵌入服务返回了空向量。")
        vectors.append([float(value) for value in vector])
    return vectors


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return -1.0
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return -1.0
    return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


def search_vector_memories(query: str, limit: int, *, permission_revision: str | None = None) -> list[dict]:
    """Return local vector matches, caching memory vectors by model and content hash."""
    with connect() as db:
        settings = {row["key"]: row["value"] for row in db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('use_vector_memory_search','use_memories_in_cloud','allow_sensitive_memories',"
            "'memory_embedding_model','memory_embedding_url')"
        )}
        if settings.get("use_vector_memory_search") != "true":
            return []
        if settings.get("use_memories_in_cloud") != "true":
            return []
        model = settings.get("memory_embedding_model", "").strip()
        endpoint = settings.get("memory_embedding_url", "http://127.0.0.1:11434/api/embed")
        if not model or not is_local_embedding_url(endpoint):
            return []
        sensitivity_clause = "sensitivity IN ('normal','sensitive')" if settings.get("allow_sensitive_memories") == "true" else "sensitivity='normal'"
        memories = [dict(row) for row in db.execute(
            "SELECT * FROM memories WHERE " + sensitivity_clause +
            " AND status='active' AND confirmation='confirmed' AND (expires_at IS NULL OR expires_at>?)",
            (now(),),
        )]
        if not memories:
            return []
        cached = {
            row["memory_id"]: row
            for row in db.execute("SELECT memory_id,model,content_hash,vector_json FROM memory_embeddings")
        }

    has_sensitive = any(memory.get("sensitivity") == "sensitive" for memory in memories)
    if not memory_permission_is_current(permission_revision, require_sensitive=has_sensitive):
        return []
    query_vector = embed_texts([query], model, endpoint)[0]
    if not memory_permission_is_current(permission_revision, require_sensitive=has_sensitive):
        return []
    missing: list[dict] = []
    vectors: dict[str, list[float]] = {}
    for memory in memories:
        content_hash = hashlib.sha256(memory["content"].encode("utf-8")).hexdigest()
        entry = cached.get(memory["id"])
        if entry and entry["model"] == model and entry["content_hash"] == content_hash:
            vectors[memory["id"]] = json.loads(entry["vector_json"])
        else:
            memory["_content_hash"] = content_hash
            missing.append(memory)

    if missing:
        if not memory_permission_is_current(permission_revision, require_sensitive=has_sensitive):
            return []
        eligible_missing = []
        with connect() as db:
            for memory in missing:
                current = db.execute(
                    "SELECT content,status,confirmation,sensitivity,expires_at FROM memories WHERE id=?",
                    (memory["id"],),
                ).fetchone()
                if (current and current["content"] == memory["content"] and current["status"] == "active"
                    and current["confirmation"] == "confirmed"
                    and current["sensitivity"] in ({"normal", "sensitive"} if settings.get("allow_sensitive_memories") == "true" else {"normal"})
                    and (not current["expires_at"] or current["expires_at"] > now())):
                    eligible_missing.append(memory)
        missing = eligible_missing
        if not missing:
            generated = []
        else:
            if not memory_permission_is_current(permission_revision, require_sensitive=has_sensitive):
                return []
            generated = embed_texts([memory["content"] for memory in missing], model, endpoint)
        if not memory_permission_is_current(permission_revision, require_sensitive=has_sensitive):
            return []
        with connect() as db:
            for memory, vector in zip(missing, generated):
                current = db.execute(
                    "SELECT content,status,confirmation,sensitivity,expires_at FROM memories WHERE id=?",
                    (memory["id"],),
                ).fetchone()
                if (not current or current["status"] != "active" or current["confirmation"] != "confirmed"
                    or current["sensitivity"] not in ({"normal", "sensitive"} if settings.get("allow_sensitive_memories") == "true" else {"normal"})
                    or current["expires_at"] and current["expires_at"] <= now()
                    or hashlib.sha256(current["content"].encode("utf-8")).hexdigest() != memory["_content_hash"]):
                    continue
                db.execute(
                    "INSERT INTO memory_embeddings(memory_id,model,content_hash,vector_json) VALUES (?,?,?,?) "
                    "ON CONFLICT(memory_id) DO UPDATE SET model=excluded.model,content_hash=excluded.content_hash,vector_json=excluded.vector_json",
                    (memory["id"], model, memory["_content_hash"], json.dumps(vector)),
                )
                vectors[memory["id"]] = vector

    ranked = []
    for memory in memories:
        if memory["id"] not in vectors:
            continue
        similarity = _cosine(query_vector, vectors[memory["id"]])
        if similarity >= MIN_VECTOR_SIMILARITY:
            memory["_vector_similarity"] = similarity
            ranked.append((similarity, memory))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked or not memory_permission_is_current(permission_revision, require_sensitive=has_sensitive):
        return []
    ranked_ids = [memory["id"] for _, memory in ranked]
    placeholders = ",".join("?" for _ in ranked_ids)
    with connect() as db:
        current_rows = db.execute(
            f"SELECT * FROM memories WHERE id IN ({placeholders}) AND status='active' "
            "AND confirmation='confirmed' AND (expires_at IS NULL OR expires_at>?)",
            (*ranked_ids, now()),
        ).fetchall()
    current_by_id = {row["id"]: dict(row) for row in current_rows}
    current_results = []
    for similarity, memory in ranked:
        latest = current_by_id.get(memory["id"])
        if not latest or latest["content"] != memory["content"] or latest["sensitivity"] != memory["sensitivity"]:
            continue
        if latest["sensitivity"] == "sensitive" and settings.get("allow_sensitive_memories") != "true":
            continue
        latest["_vector_similarity"] = similarity
        current_results.append(latest)
    return current_results[:max(0, limit)]
