"""Persistent opt-in, scoped to the configured model destination."""

from uuid import uuid4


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
