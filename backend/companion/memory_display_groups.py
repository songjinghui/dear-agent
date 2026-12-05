"""Derive reversible display-only groups for semantically equivalent memories."""

from __future__ import annotations

import json
import math
import re

import httpx

from .common import now
from .memory_display_vectors import local_display_vectors


DISPLAY_GROUP_SIMILARITY = 0.88
_NORMALIZE = re.compile(r"[\s，。！？、；：,.!?;:'\"“”‘’「」『』（）()【】\[\]{}]")
_POLARITY_MARKERS = ("不喜欢", "不爱", "讨厌", "不想", "不是", "并非", "没有", "没")
_CHANGE_MARKERS = ("以前", "过去", "曾经", "现在", "目前", "后来", "不再", "更喜欢", "改为", "换成")


def _normalized_content(value: str) -> str:
    return _NORMALIZE.sub("", value).casefold()


def _eligible(memory: dict) -> bool:
    return (
        bool(memory.get("content", "").strip())
        and memory.get("status") == "active"
        and memory.get("confirmation") == "confirmed"
        and memory.get("sensitivity") == "normal"
        and memory.get("memory_type") in {"semantic", "episodic"}
        and (not memory.get("expires_at") or memory["expires_at"] > now())
    )


def _cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        return -1.0
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if not left_norm or not right_norm:
        return -1.0
    return sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)


def _contradiction_guard(left: str, right: str) -> bool:
    return all((marker in left) == (marker in right) for marker in _POLARITY_MARKERS + _CHANGE_MARKERS)


def annotate_memory_display_groups(memories: list[dict]) -> list[dict]:
    """Attach deterministic display group ids without changing stored memories or projections."""
    result = [{**memory, "display_group_id": memory["id"]} for memory in memories]
    eligible = [memory for memory in result if _eligible(memory) and memory.get("topic_id")]
    if len(eligible) < 2:
        return result

    parents = {memory["id"]: memory["id"] for memory in eligible}

    def find(memory_id: str) -> str:
        while parents[memory_id] != memory_id:
            parents[memory_id] = parents[parents[memory_id]]
            memory_id = parents[memory_id]
        return memory_id

    def join(left: dict, right: dict, *, require_complete_link: bool = False) -> None:
        left_root, right_root = find(left["id"]), find(right["id"])
        if left_root != right_root:
            if require_complete_link:
                left_members = [item for item in eligible if find(item["id"]) == left_root]
                right_members = [item for item in eligible if find(item["id"]) == right_root]
                for left_member in left_members:
                    for right_member in right_members:
                        if (
                            (left_member["topic_id"], left_member["memory_type"])
                            != (right_member["topic_id"], right_member["memory_type"])
                            or not _contradiction_guard(left_member["content"], right_member["content"])
                            or _cosine(vectors.get(left_member["id"], []), vectors.get(right_member["id"], []))
                            < DISPLAY_GROUP_SIMILARITY
                        ):
                            return
            parents[max(left_root, right_root)] = min(left_root, right_root)

    by_exact_content: dict[tuple[str, str, str], list[dict]] = {}
    for memory in eligible:
        key = (memory["topic_id"], memory["memory_type"], _normalized_content(memory["content"]))
        by_exact_content.setdefault(key, []).append(memory)
    for duplicates in by_exact_content.values():
        for duplicate in duplicates[1:]:
            join(duplicates[0], duplicate)

    vectors: dict[str, list[float]] = {}
    try:
        vectors = local_display_vectors(eligible)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        # Exact normalized duplicates remain grouped if local Ollama is unavailable.
        vectors = {}

    for index, left in enumerate(eligible):
        left_vector = vectors.get(left["id"])
        if left_vector is None:
            continue
        for right in eligible[index + 1:]:
            if (left["topic_id"], left["memory_type"]) != (right["topic_id"], right["memory_type"]):
                continue
            if not _contradiction_guard(left["content"], right["content"]):
                continue
            right_vector = vectors.get(right["id"])
            if right_vector and _cosine(left_vector, right_vector) >= DISPLAY_GROUP_SIMILARITY:
                join(left, right, require_complete_link=True)

    roots: dict[str, list[str]] = {}
    for memory in eligible:
        roots.setdefault(find(memory["id"]), []).append(memory["id"])
    group_by_id = {
        memory_id: min(ids)
        for ids in roots.values()
        for memory_id in ids
    }
    for memory in result:
        if memory["id"] in group_by_id:
            memory["display_group_id"] = group_by_id[memory["id"]]
    return result
