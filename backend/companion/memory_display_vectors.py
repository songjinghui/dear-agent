"""Local, opt-in embedding cache used only to derive memory display groups."""

from __future__ import annotations

import hashlib
import json

from .common import connect, now
from .memory_embeddings import embed_texts, is_local_embedding_url


def local_display_vectors(memories: list[dict]) -> dict[str, list[float]]:
    with connect() as db:
        settings = {row["key"]: row["value"] for row in db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('use_vector_memory_search','memory_embedding_model','memory_embedding_url')"
        )}
    model = settings.get("memory_embedding_model", "").strip()
    endpoint = settings.get("memory_embedding_url", "http://127.0.0.1:11434/api/embed")
    if settings.get("use_vector_memory_search") != "true" or not model or not is_local_embedding_url(endpoint):
        return {}

    hashes = {item["id"]: hashlib.sha256(item["content"].encode("utf-8")).hexdigest() for item in memories}
    placeholders = ",".join("?" for _ in hashes)
    with connect() as db:
        cached = {
            row["memory_id"]: json.loads(row["vector_json"])
            for row in db.execute(
                f"SELECT memory_id,model,content_hash,vector_json FROM memory_embeddings WHERE memory_id IN ({placeholders})",
                list(hashes),
            )
            if row["model"] == model and hashes.get(row["memory_id"]) == row["content_hash"]
        }
        current = {
            row["id"]: dict(row)
            for row in db.execute(
                f"SELECT id,content,memory_type,topic_id,sensitivity,confirmation,status,expires_at "
                f"FROM memories WHERE id IN ({placeholders})",
                list(hashes),
            )
        }

    missing = [
        item for item in memories
        if item["id"] not in cached
        and item["id"] in current
        and current[item["id"]]["content"] == item["content"]
        and current[item["id"]]["memory_type"] == item.get("memory_type")
        and current[item["id"]]["topic_id"] == item.get("topic_id")
        and current[item["id"]]["sensitivity"] == "normal"
        and current[item["id"]]["confirmation"] == "confirmed"
        and current[item["id"]]["status"] == "active"
        and (not current[item["id"]]["expires_at"] or current[item["id"]]["expires_at"] > now())
    ]
    if missing:
        generated = embed_texts([item["content"] for item in missing], model, endpoint)
        if _read_vector_setting() != "true":
            return {}
        with connect() as db:
            for item, vector in zip(missing, generated):
                content_hash = hashes[item["id"]]
                current = db.execute(
                    "SELECT content,memory_type,topic_id,sensitivity,confirmation,status,expires_at "
                    "FROM memories WHERE id=?",
                    (item["id"],),
                ).fetchone()
                if (
                    not current
                    or current["content"] != item["content"]
                    or current["memory_type"] != item.get("memory_type")
                    or current["topic_id"] != item.get("topic_id")
                    or current["sensitivity"] != "normal"
                    or current["confirmation"] != "confirmed"
                    or current["status"] != "active"
                    or current["expires_at"] and current["expires_at"] <= now()
                ):
                    continue
                db.execute(
                    "INSERT INTO memory_embeddings(memory_id,model,content_hash,vector_json) VALUES (?,?,?,?) "
                    "ON CONFLICT(memory_id) DO UPDATE SET model=excluded.model,"
                    "content_hash=excluded.content_hash,vector_json=excluded.vector_json",
                    (item["id"], model, content_hash, json.dumps(vector)),
                )
                cached[item["id"]] = vector
    return cached


def _read_vector_setting() -> str | None:
    with connect() as db:
        row = db.execute("SELECT value FROM settings WHERE key='use_vector_memory_search'").fetchone()
    return row["value"] if row else None
