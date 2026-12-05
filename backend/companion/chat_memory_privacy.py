"""Remove revoked memory text from provider-facing system context."""


from .memory_permissions import memory_selection_is_current


def remove_memory_text(value: str, memory_contents: list[str]) -> str:
    cleaned = value
    for content in memory_contents:
        cleaned = cleaned.replace(content, "")
    return cleaned


def scrub_memory_messages(messages: list[dict], memory_contents: list[str]) -> list[dict]:
    return [
        {**item, "content": remove_memory_text(item["content"], memory_contents)}
        if item.get("role") in {"system", "developer"} and isinstance(item.get("content"), str) else item
        for item in messages
    ]


def memory_export_authorized(context: dict) -> bool:
    return memory_selection_is_current(
        context.get("memory_permission_revision"), context.get("memory_references", []),
        require_sensitive=bool(context.get("memory_requires_sensitive")),
        approved_sensitive=context.get("approved_sensitive", {}),
    )
