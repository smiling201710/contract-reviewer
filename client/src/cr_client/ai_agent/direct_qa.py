"""Hỏi đáp "đọc sẵn": luật + Playbook + toàn văn hợp đồng nằm sẵn trong ngữ cảnh.

Thứ tự cố định: lời dặn → điều luật → Playbook → hợp đồng → hội thoại → câu hỏi. Máy chủ giữ KV
cache của phần đầu nên từ câu thứ hai chỉ phải đọc câu hỏi mới. Hợp đồng quá dài thì trả None và
agent dùng cách cũ (tra bằng công cụ); không bao giờ lặng lẽ cắt bớt hợp đồng.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from cr_shared.schemas import (
    MAX_CHAT_MESSAGES,
    MAX_CONTRACT_CHARS,
    ChatKnowledge,
    ChatMessage,
    ClauseItem,
    ContextItem,
    ContractMeta,
)

from ..knowledge import LawArticle, PlaybookRule, law_date
from .rag import knowledge_items

DIRECT_TOOLS = ("list_findings", "lookup_law", "reaudit_clause")
ANSWER_TOKENS = 1024
OVERHEAD_TOKENS = 1500  # lời dặn, mô tả công cụ, thẻ định dạng (đo được khoảng 1.300)
HISTORY_TOKENS = 2000  # tối thiểu phải còn cho hội thoại, nếu không thì dùng cách cũ


def estimate_tokens(text: str) -> int:
    """Ước lượng dư: tiếng Việt đo được 3,3-3,7 ký tự/token; chữ số tính riêng từng số."""
    digits = sum(ch.isdigit() for ch in text)
    return math.ceil((len(text) - digits) / 3) + digits


def contract_text(clauses: Sequence[ClauseItem]) -> str:
    parts = []
    for c in clauses:
        if not c.text.strip():
            continue
        head = "" if c.text.lstrip().startswith(c.title) else f" {c.title}"
        parts.append(f"[{c.clause_id}]{head}\n{c.text}")
    return "\n\n".join(parts)


def build_knowledge(
    clauses: Sequence[ClauseItem],
    rules: Sequence[PlaybookRule],
    laws: Sequence[LawArticle],
    meta: ContractMeta,
) -> ChatKnowledge | None:
    """Luật chọn theo loại hợp đồng và ngày ký, quy tắc đang bật, toàn văn hợp đồng."""
    text = contract_text(clauses)
    if not text or len(text) > MAX_CONTRACT_CHARS:
        return None
    items = knowledge_items([], laws, meta.contract_type, on=law_date(meta))
    return ChatKnowledge(
        laws=[i.to_context() for i in sorted(items, key=lambda i: i.ref_id)],
        playbook=[
            ContextItem(kind="PLAYBOOK_RULE", ref_id=r.ref_id, text=r.context_text())
            for r in rules
            if r.enabled
        ],
        contract=text,
    )


def history_budget(knowledge: ChatKnowledge, context: int) -> int | None:
    """Số token còn lại cho hội thoại; None: không đủ chỗ, phải dùng cách cũ."""
    fixed = estimate_tokens(knowledge.contract) + sum(
        estimate_tokens(i.text) + 12 for i in (*knowledge.laws, *knowledge.playbook)
    )
    left = context - ANSWER_TOKENS - OVERHEAD_TOKENS - fixed
    return left if left >= HISTORY_TOKENS else None


def _cost(m: ChatMessage) -> int:
    return estimate_tokens(m.content + "".join(str(c.arguments) for c in m.tool_calls)) + 8


def direct_history(
    messages: Sequence[ChatMessage], turn_start: int, budget: int, note_prefix: str
) -> list[ChatMessage] | None:
    """Các lượt cũ (chỉ câu hỏi và câu trả lời) + toàn bộ lượt hiện tại; None nếu không vừa.

    Hết chỗ thì bỏ hẳn một nửa phần cũ thay vì bỏ dần từng lượt: bỏ dần sẽ làm lệch phần đầu ở mọi
    câu hỏi sau đó và mất tác dụng của KV cache.
    """
    turns: list[list[ChatMessage]] = []
    for m in messages[:turn_start]:
        if m.role == "user" and not m.content.startswith(note_prefix):
            turns.append([m])
        elif m.role == "assistant" and m.content and not m.tool_calls and turns:
            turns[-1] = [turns[-1][0], m]  # câu trả lời cuối cùng của lượt
    turns = [t for t in turns if len(t) == 2]
    now = list(messages[turn_start:])
    room, slots = budget - sum(map(_cost, now)), MAX_CHAT_MESSAGES - len(now)
    if room < 0 or slots < 0:
        return None
    # chừa chỗ cố định cho lượt hiện tại để điểm cắt không phụ thuộc độ dài câu hỏi
    limit, count = budget // 2, (MAX_CHAT_MESSAGES - 10) // 2
    kept: list[list[ChatMessage]] = []
    for t in turns:
        kept.append(t)
        if len(kept) > count or sum(_cost(m) for x in kept for m in x) > limit:
            kept = kept[(len(kept) + 1) // 2 :]
    old = [m for t in kept for m in t]
    if len(old) > slots or sum(map(_cost, old)) > room:
        old = []
    return old + now
