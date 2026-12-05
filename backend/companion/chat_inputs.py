"""Validated chat inputs."""

import re

from pydantic import BaseModel, Field


class MemoryPreviewInput(BaseModel):
    session_id: str
    content: str = Field(min_length=1, max_length=20000)


class ChatInput(MemoryPreviewInput):
    sensitive_approvals: dict[str, str] = Field(default_factory=dict, max_length=4)
    retry: bool = False


def memory_directive(text: str) -> str | None:
    match = re.match(r"^\s*(?:请)?记住(?:这个|一下)?[：:]\s*(.+?)\s*$", text, re.S)
    return match.group(1).strip() if match else None
