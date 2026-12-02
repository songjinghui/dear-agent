"""Fit optional retrieval as whole records, including their source metadata."""

from .context_budget import estimate_message_tokens
from .context_builder import _archive_context, _memory_context


OMITTED_RETRIEVAL_NOTE = (
    "\n\n上下文预算提示：部分检索资料未附加；本轮提供的记忆和历史资料不是完整记录。"
    "缺少依据时请说明不确定，不要把未提供的信息当作不存在。"
)


def fit_retrieval_to_budget(memories: list[dict], archives: list[dict], token_budget: int):
    def cost(selected_memories, selected_archives, notice=""):
        text = _memory_context(selected_memories) + _archive_context(selected_archives) + notice
        return estimate_message_tokens([{"content": text}]) if text else 0

    if cost(memories, archives) <= token_budget:
        return list(memories), list(archives), ""
    notice = OMITTED_RETRIEVAL_NOTE if cost([], [], OMITTED_RETRIEVAL_NOTE) <= token_budget else ""
    selected_memories, selected_archives = [], []
    # Exact archive hits answer explicit "what happened" requests. Reserve
    # space for them before optional memories, while leaving ordinary archive
    # context at its previous priority after memories.
    matched_archives = [item for item in archives if item.get("matched", False)]
    neighboring_archives = [item for item in archives if not item.get("matched", False)]
    for archive in matched_archives:
        if cost(selected_memories, [*selected_archives, archive], notice) <= token_budget:
            selected_archives.append(archive)
    for memory in memories:
        if cost([*selected_memories, memory], selected_archives, notice) <= token_budget:
            selected_memories.append(memory)
    for archive in neighboring_archives:
        if cost(selected_memories, [*selected_archives, archive], notice) <= token_budget:
            selected_archives.append(archive)
    return selected_memories, selected_archives, notice
