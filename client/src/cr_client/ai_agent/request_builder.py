"""Đóng gói yêu cầu gửi máy chủ: một điều khoản + ngữ cảnh RAG, không bao giờ gửi cả hợp đồng."""

from __future__ import annotations

import hashlib
import json

from cr_shared.schemas import (
    MAX_CONTEXT_ITEMS,
    ClauseItem,
    ContextItem,
    ContractMeta,
    HealthResponse,
    InferRequest,
    Paragraph,
    Party,
)

OUTLINE_CHARS = 3000  # CLASSIFY chỉ cần phần đầu và danh sách tiêu đề


def outline_clause(paragraphs: list[Paragraph], clauses: list[ClauseItem]) -> ClauseItem:
    """Bản tóm lược cấu trúc: phần mở đầu (cắt ngắn) + tiêu đề các điều khoản."""
    preamble = next((c for c in clauses if c.clause_id == "c00"), None)
    head = preamble.text[:OUTLINE_CHARS] if preamble else ""
    titles = "\n".join(c.title for c in clauses if c.clause_id != "c00")
    ids = preamble.paragraph_ids if preamble else [paragraphs[0].paragraph_id]
    return ClauseItem(
        clause_id="outline",
        title="Tóm lược hợp đồng",
        paragraph_ids=ids,
        text=f"{head}\n---\n{titles}".strip(),
    )


def classify_request(outline: ClauseItem) -> InferRequest:
    return InferRequest(task="CLASSIFY", clause=outline, max_output_tokens=256)


def audit_request(
    meta: ContractMeta,
    clause: ClauseItem,
    context: list[ContextItem],
    retry_feedback: str | None = None,
    focus: str | None = None,
) -> InferRequest:
    return InferRequest(
        task="AUDIT_CLAUSE",
        meta=meta,
        clause=clause,
        context=context[:MAX_CONTEXT_ITEMS],
        retry_feedback=retry_feedback,
        focus=focus[:300] if focus else None,
    )


def missing_request(
    meta: ContractMeta, outline: ClauseItem, candidates: list[ContextItem]
) -> InferRequest:
    return InferRequest(
        task="MISSING_CLAUSE",
        meta=meta,
        clause=outline,
        context=candidates[:MAX_CONTEXT_ITEMS],
        max_output_tokens=512,
    )


def retry_feedback(bad_quotes: list[str]) -> str:
    quoted = "; ".join(f"“{q[:120]}”" for q in bad_quotes[:5])
    return (
        "Các trích dẫn sau không có nguyên văn trong điều khoản: "
        f"{quoted}. Chỉ trích nguyên văn từ điều khoản, hoặc bỏ phát hiện đó."
    )[:1000]


def backend_id(host_name: str, health: HealthResponse) -> str:
    """Mọi thứ phía máy chủ quyết định câu trả lời: mô hình, adapter, phiên bản prompt.

    Máy chủ cũ không báo phiên bản prompt thì giữ dạng khóa cũ, để dòng đã lưu còn dùng được.
    """
    parts = [host_name, str(health.model), str(health.adapter_version)]
    if health.prompt_version:
        parts.append(health.prompt_version)
    return ":".join(parts)


def cache_key(request: InferRequest, backend_id: str) -> str:
    """Khóa cache: mọi thứ ảnh hưởng tới kết quả, trừ request_id."""
    payload = request.model_dump(mode="json", exclude={"request_id"})
    payload["backend"] = backend_id
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# (từ khóa trên tiêu đề, loại hợp đồng, có phải hợp đồng thương mại)
_TYPE_KEYWORDS = [
    ("HỢP ĐỒNG LAO ĐỘNG", "LABOR", False),
    ("HỢP ĐỒNG MUA BÁN", "SALE", True),
    ("DỊCH VỤ", "SERVICE", True),
    ("BẢO MẬT", "NDA", True),
]


def guess_meta(outline_text: str, our_party: Party = "NEUTRAL") -> ContractMeta:
    """Nhận diện loại hợp đồng theo từ khóa — dùng khi máy chủ không phân loại được."""
    head = outline_text.upper()[:OUTLINE_CHARS]
    for key, ctype, commercial in _TYPE_KEYWORDS:
        if key in head:
            return ContractMeta(contract_type=ctype, is_commercial=commercial, our_party=our_party)
    return ContractMeta(contract_type="OTHER", is_commercial=False, our_party=our_party)
