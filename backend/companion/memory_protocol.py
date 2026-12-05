"""Structured side-channel contract for proposing memories during chat."""

from __future__ import annotations

import json
import re


MAX_MEMORY_CANDIDATES = 32

MEMORY_RESPONSE_INSTRUCTIONS = """
请以一个 JSON 对象返回本轮结果，格式为：
{"reply":"给用户看的正常回复","memory_candidates":[{"content":"简洁、可独立理解的记忆","memory_type":"working|episodic|semantic","importance":1,"sensitivity":"normal","evidence":"从本轮用户原话逐字摘录的一段连续文本","rationale":"为什么这条内容值得记忆","expires_at":null}]}
要求：reply 是唯一给用户看的回答；只提取用户本轮明确表达且未来有复用价值的内容。候选按彼此无关的持续事项划分，而不是按零散细节划分：同一趟旅行、同一个计划或同一段持续经历的时间、期待、进度和准备，应整合成一条主题记忆；content 可以用换行和短横线保留多项细节。明确记录用户对旧事实的纠正、变化或失效，不得因候选数量限制省略；不能可靠判断主体/属性/变化时将其保留为未决候选。没有合适候选时使用空数组。evidence 必须逐字来自本轮用户消息；不能根据助手的话、猜测、一次性情绪或一般常识创建用户记忆。把具体待办归为 working、具体经历归为 episodic、稳定偏好或事实归为 semantic。新候选的 sensitivity 一律使用 normal；不得根据内容、主题或推断自动标记 sensitive/private，只有用户在界面主动选择时才设置。最多输出 32 条；若存在更多重要项，按纠正/失效、其他明确变化、其余新事实的顺序优先，并在对象中设置 memory_candidates_overflow 为未列出的条数。只输出 JSON，不要 Markdown。
""".strip() + "\n每个 memory_candidate 还必须包含 topic：不超过 120 字的简短事项主题，用来区分同一会话中的不同持续事项。自动确认仅用于本地规则能够核对的普通、肯定、明确本人陈述；引用、否定、假设、计划被改写成现状、主体含糊或候选与原话不符都不得自动确认。"


_NEGATION_OR_UNCERTAINTY = (
    "不", "没有", "没", "未曾", "从不", "拒绝", "并非", "不是",
    "如果", "假如", "要是", "万一", "可能", "也许", "大概", "似乎", "听说",
    "计划", "打算", "准备", "将要", "明年", "将来",
)
_ATTRIBUTION = (
    "朋友说", "同事说", "他说", "她说", "他们说", "别人说", "有人说", "引用", "转述",
    "朋友喜欢", "同事喜欢", "家人喜欢", "伴侣喜欢", "孩子喜欢", "医生说", "老师说",
    "朋友提到", "同事提到", "听朋友说", "听同事说", "我觉得", "我认为", "我猜", "我怀疑",
)
_ATTRIBUTION_VERB = re.compile(r"说|提到|告诉|表示|转述|引用|认为|觉得|猜|怀疑")
_QUOTE_PAIRS = {"“": "”", "‘": "’", "「": "」", "『": "』", "\"": "\"", "'": "'", "《": "》"}
_OTHER_PERSON_AFTER_FIRST_PERSON = re.compile(
    r"^\s*我(?:的)?(?:朋友|同事|家人|亲戚|父母|爸爸|妈妈|爸|妈|哥哥|姐姐|弟弟|妹妹|兄弟姐妹|"
    r"爷爷|奶奶|外公|外婆|祖父母|配偶|伴侣|爱人|妻子|丈夫|男友|女友|男朋友|女朋友|对象|"
    r"儿子|女儿|孩子|小孩|老板|上司|医生|老师|同学|室友|宠物|猫|狗)"
)
_COLLECTIVE_SUBJECT = re.compile(r"^\s*我(?:们|和|与|跟)")
_INTERPRETIVE_STANCE = re.compile(r"^\s*我(?:觉得|认为|想|希望|猜|怀疑|听说|可能|担心)")
_CHANGE_MARKERS = (
    "更喜欢", "更倾向", "以前", "过去", "从前", "不再", "改成", "改为", "换成", "现在开始",
    "变得", "后来开始", "最近开始",
)
_NORMALIZE_CLAIM = re.compile(r"[\s，。！？、；：,.!?;:'\"“”‘’「」『』（）()【】\[\]{}]")


def _claim_matches_evidence(content: str, evidence: str) -> bool:
    def normalize(value: str) -> str:
        value = _NORMALIZE_CLAIM.sub("", value).lower()
        for prefix in ("用户本人", "用户", "本人", "我的", "我", "目前", "现在", "一直"):
            value = value.replace(prefix, "")
        return value.replace("的", "")

    claim = normalize(content)
    quote = normalize(evidence)
    return len(claim) >= 2 and claim in quote


def _quoted_before(message: str, end: int) -> bool:
    open_quotes: list[str] = []
    for char in message[:end]:
        if open_quotes and char == open_quotes[-1]:
            open_quotes.pop()
        elif char in _QUOTE_PAIRS:
            open_quotes.append(_QUOTE_PAIRS[char])
    return bool(open_quotes)


def _has_direct_source_context(message: str, evidence: str) -> bool:
    boundaries = "。！？!?;\n"
    contrasts = ("但是", "不过", "然而", "可是", "相反", "但")
    corrections = ("并不是", "不是", "并非", "并没有", "没有", "不对", "其實不是", "其实不是", "记错", "記錯")
    start = 0
    while True:
        position = message.find(evidence, start)
        if position < 0:
            return False
        prefix = message[:position]
        clause_start = max((prefix.rfind(char) for char in boundaries), default=-1) + 1
        context = prefix[clause_start:]
        contrast = max((context.rfind(marker) for marker in contrasts), default=-1)
        if contrast >= 0:
            marker = next(marker for marker in contrasts if context.rfind(marker) == contrast)
            context = context[contrast + len(marker):]
        attributed = (
            _OTHER_PERSON_AFTER_FIRST_PERSON.match(context)
            or any(marker in context for marker in _ATTRIBUTION)
            or _ATTRIBUTION_VERB.search(context)
        )
        uncertain = any(marker in context for marker in _NEGATION_OR_UNCERTAINTY)
        suffix = message[position + len(evidence):].lstrip()
        suffix_before_stop = re.split(r"[。;\n]", suffix, maxsplit=1)[0]
        question_claim = "?" in suffix_before_stop or "？" in suffix_before_stop
        next_clause = suffix.lstrip("。！？!?;\n ")
        next_clause = re.split(r"[。！？!?;\n]", next_clause, maxsplit=1)[0]
        contradicted = any(marker in next_clause for marker in corrections)
        if not _quoted_before(message, position) and not attributed and not uncertain and not question_claim and not contradicted:
            return True
        start = position + 1


def _is_auto_confirmable(candidate: dict, evidence: str, current_user_message: str) -> bool:
    if not re.match(r"^\s*(?:我(?!们)|本人)(?:的)?", evidence):
        return False
    if not _has_direct_source_context(current_user_message, evidence):
        return False
    if _OTHER_PERSON_AFTER_FIRST_PERSON.match(evidence):
        return False
    if _COLLECTIVE_SUBJECT.match(evidence):
        return False
    if _INTERPRETIVE_STANCE.match(evidence) or any(marker in evidence for marker in _CHANGE_MARKERS):
        return False
    if any(marker in evidence for marker in _NEGATION_OR_UNCERTAINTY + _ATTRIBUTION):
        return False
    if any(char in evidence for char in "\"'“”‘’「」『』"):
        return False
    if candidate["sensitivity"] != "normal":
        return False
    return _claim_matches_evidence(candidate["content"], evidence)


def pending_memory_merge_instructions(suggestions: list[dict]) -> str:
    """Tell the model how to update a duplicate normal pending fact."""
    if not suggestions:
        return ""
    visible = [
        {"id": item["id"], "topic": item.get("topic", ""), "content": item["content"], "memory_type": item["memory_type"]}
        for item in suggestions
    ]
    return (
        "\n\n以下是本会话里仍待用户整理的普通记忆候选。若本轮是在重复、修正或补充其中同一持续事项（例如同一趟旅行、同一个计划），"
        "请将时间、期待、进度等细节整合为一条主题记忆，并在该候选加入 merge_with，值必须是对应候选的 id；"
        "不要另建重复候选。整合后的 content 应保留各项细节，可用换行和短横线组织。"
        "只有与既有候选无关的事项才不要设置 merge_with。"
        "不要合并敏感或严格私密信息。\n"
        f"待整理候选：{json.dumps(visible, ensure_ascii=False)}"
    )


def _decode_object(raw: str) -> dict | None:
    text = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _partial_reply(raw: str) -> str | None:
    """Recover a completed reply string when a trailing candidate array was cut off."""
    match = re.search(r'["\']reply["\']\s*:\s*', raw)
    if not match:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(raw[match.end():].lstrip())
    except (json.JSONDecodeError, TypeError):
        return None
    return value.strip() if isinstance(value, str) and value.strip() else None


def parse_agent_response(raw: str, current_user_message: str) -> dict:
    """Parse the side channel; fail open for chat and fail closed for memory."""
    fallback = {"reply": raw, "memory_candidates": [], "candidate_overflow": 0}
    payload = _decode_object(raw)
    if not payload:
        reply = _partial_reply(raw)
        return {"reply": reply, "memory_candidates": [], "candidate_overflow": 0} if reply else fallback
    if not isinstance(payload.get("reply"), str) or not payload["reply"].strip():
        return fallback

    candidates = []
    raw_candidates = payload.get("memory_candidates", [])
    if not isinstance(raw_candidates, list):
        raw_candidates = []
    model_overflow = payload.get("memory_candidates_overflow", 0)
    if isinstance(model_overflow, bool) or not isinstance(model_overflow, int) or model_overflow < 0:
        model_overflow = 0
    overflow = max(model_overflow, max(0, len(raw_candidates) - MAX_MEMORY_CANDIDATES))
    for candidate in raw_candidates[:MAX_MEMORY_CANDIDATES]:
        if not isinstance(candidate, dict):
            continue
        content = candidate.get("content")
        evidence = candidate.get("evidence")
        memory_type = candidate.get("memory_type")
        if not isinstance(content, str) or not content.strip() or len(content) > 5000:
            continue
        if not isinstance(evidence, str) or not evidence.strip() or evidence not in current_user_message:
            continue
        if memory_type not in {"working", "episodic", "semantic"}:
            continue
        # Sensitivity is user-controlled metadata, not an inference from model output or content.
        sensitivity = "normal"
        importance = candidate.get("importance", 3)
        if isinstance(importance, bool) or not isinstance(importance, int) or not 1 <= importance <= 5:
            importance = 3
        expires_at = candidate.get("expires_at")
        if not isinstance(expires_at, str) or not expires_at.strip():
            expires_at = None
        topic = candidate.get("topic", "")
        if not isinstance(topic, str):
            topic = ""
        topic = topic.strip()
        if len(topic) > 120:
            topic = ""
        parsed_candidate = {
            "topic": topic,
            "content": content.strip(),
            "memory_type": memory_type,
            "importance": importance,
            "sensitivity": sensitivity,
            "evidence": evidence,
            "rationale": str(candidate.get("rationale", ""))[:500],
            "expires_at": expires_at,
            "merge_with": candidate.get("merge_with")[:128] if isinstance(candidate.get("merge_with"), str) else None,
        }
        parsed_candidate["auto_save"] = _is_auto_confirmable(parsed_candidate, evidence, current_user_message)
        candidates.append(parsed_candidate)
    return {"reply": payload["reply"].strip(), "memory_candidates": candidates, "candidate_overflow": overflow}
