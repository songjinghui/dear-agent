"""Choose a local retrieval topic without cutting the conversation itself."""

import re

from .memory_context import _terms

URL = re.compile(r"https?://[^\s<>]+", re.I)
MATERIAL_TASK = re.compile(r"总结|概括|提炼|翻译|转写|字幕|简介")
PERSONAL = re.compile(r"我的|我自己|对我|适合我|我适合|结合我|根据我")
FOLLOW_UP = re.compile(r"^(?:再试试|继续|展开(?:说说)?|那个怎么样|(?:刚才|上面)?(?:这[个点]|那[个点]|第[一二三四五六七八九十0-9]+点)(?:展开(?:说说)?|详细说说|呢|怎么样)?)[。？！?！\s]*$")


def retrieval_query(content: str, history: list[dict]) -> str:
    text = URL.sub("", content).strip()
    # Summarizing an external source is not a request for personal background.
    if not PERSONAL.search(text) and (URL.search(content) or MATERIAL_TASK.search(text)):
        return ""
    if FOLLOW_UP.fullmatch(text) or not _terms(text):
        # A pronoun-only follow-up may inherit the most recent user topic, not
        # every topic in a saved summary or the assistant's generated text.
        recent = history[-8:]
        for index in range(len(recent) - 1, -1, -1):
            if recent[index].get("role") == "user":
                return retrieval_query(recent[index]["content"], recent[:index])
        return ""
    return text
