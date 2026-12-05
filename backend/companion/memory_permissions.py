"""Persistent opt-in, scoped to the configured model destination."""

import hashlib
from uuid import uuid4
from datetime import datetime, timezone

from .common import connect


def destination(settings: dict) -> tuple:
    provider = settings.get("provider", "openai-compatible")
    if provider != "openai-compatible":
        return (provider,)
    return (provider, settings.get("base_url", "").rstrip("/"),
            settings.get("model", ""), settings.get("api_protocol", "chat_completions"))


def update_permissions(values: dict, previous: dict) -> None:
    changed_destination = destination(values) != destination(previous)
    old_sensitive = previous.get("allow_sensitive_memories") == "true"
    values["allow_sensitive_memories"] = bool(
        values["allow_sensitive_memories"] and values["use_memories_in_cloud"]
        and not (old_sensitive and changed_destination)
    )
    flags = ("use_memories_in_cloud", "allow_sensitive_memories", "use_archive_history")
    changed_permissions = any(values[key] != (previous.get(key) == "true") for key in flags)
    values["memory_permission_revision"] = (
        str(uuid4()) if changed_permissions or changed_destination
        else previous.get("memory_permission_revision", "initial")
    )


def memory_permission_is_current(expected_revision: str | None, *, require_sensitive: bool = False) -> bool:
    """Re-read the durable grant immediately before a memory-bearing external call."""
    with connect() as db:
        values = {row["key"]: row["value"] for row in db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('use_memories_in_cloud','allow_sensitive_memories','memory_permission_revision')"
        )}
    if values.get("use_memories_in_cloud") != "true":
        return False
    if expected_revision and values.get("memory_permission_revision", "initial") != expected_revision:
        return False
    return not require_sensitive or values.get("allow_sensitive_memories") == "true"


def memory_selection_is_current(
    expected_revision: str | None, references: list[dict], *, require_sensitive: bool = False,
    approved_sensitive: dict[str, str] | None = None,
) -> bool:
    """Revalidate durable access, exact per-turn approvals, and selected facts."""
    if not references:
        return False
    ids = list(dict.fromkeys(str(item.get("id", "")) for item in references if item.get("id")))
    if len(ids) != len(references):
        return False
    placeholders = ",".join("?" for _ in ids)
    with connect() as db:
        settings = {row["key"]: row["value"] for row in db.execute(
            "SELECT key,value FROM settings WHERE key IN "
            "('use_memories_in_cloud','allow_sensitive_memories','memory_permission_revision')"
        )}
        if settings.get("use_memories_in_cloud") != "true":
            return False
        if expected_revision and settings.get("memory_permission_revision", "initial") != expected_revision:
            return False
        rows = db.execute(
            f"SELECT id,content,sensitivity,status,confirmation,expires_at FROM memories WHERE id IN ({placeholders})",
            ids,
        ).fetchall()
    current = {row["id"]: dict(row) for row in rows}
    persistent_sensitive_grant = settings.get("allow_sensitive_memories") == "true"
    approvals = approved_sensitive or {}
    for reference in references:
        row = current.get(reference["id"])
        if (not row or row["status"] != "active" or row["confirmation"] != "confirmed"
            or row["content"] != reference.get("content")
            or row["sensitivity"] != reference.get("sensitivity", "normal")):
            return False
        if row["expires_at"] != reference.get("expires_at"):
            return False
        if row["expires_at"]:
            try:
                expires = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            except ValueError:
                return False
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if expires <= datetime.now(timezone.utc):
                return False
        if row["sensitivity"] == "sensitive" and not persistent_sensitive_grant:
            fingerprint = hashlib.sha256(row["content"].encode("utf-8")).hexdigest()
            if approvals.get(row["id"]) != fingerprint:
                return False
    if require_sensitive and not any(item.get("sensitivity") == "sensitive" for item in references):
        return False
    return True
