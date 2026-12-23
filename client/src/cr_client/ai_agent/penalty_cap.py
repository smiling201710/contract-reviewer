"""Bỏ nhận định "vượt trần phạt 8%" của mô hình khi trần đó không áp dụng cho hợp đồng.

Trần 8% nằm ở Điều 301 Luật Thương mại 2005; ngày hết áp dụng lấy từ dữ liệu điều luật của ứng dụng
(``LawArticle.effective_to``), không viết lại ở đây. Không biết ngày giao kết thì giữ nguyên.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from cr_shared.schemas import ContractMeta, RiskFinding

from ..knowledge import LawArticle

CAP_ARTICLE = "LTM2005-301"

_I = re.IGNORECASE
_CAP = re.compile(r"(?<![\d.,])0?8(?:[.,]0+)?\s*(?:%|phần trăm)", _I)
_LIMIT = re.compile(
    r"vượt|cao hơn|quá mức|không quá|tối đa|mức trần|\btrần\b|giới hạn|lớn hơn|trên mức", _I
)
# câu chỉ nói tiếp hậu quả của việc vượt trần, không nêu vấn đề mới
_FOLLOW = re.compile(
    r"phần vượt|vượt trần|mức luật (?:cho phép|định)|luật cho phép|quá cao so với"
    r"|theo luật thương mại|điều 301",
    _I,
)
_CAP_BASIS = re.compile(r"\b301\b")


def _is_cap(sentence: str) -> bool:
    return bool(_CAP.search(sentence) and _LIMIT.search(sentence))


def cap_applies(meta: ContractMeta, laws: Sequence[LawArticle]) -> bool:
    article = next((a for a in laws if a.code == CAP_ARTICLE), None)
    if meta.signed_on is None or article is None:
        return True
    return article.in_force_on(meta.signed_on)


def drop_expired_cap(
    findings: Sequence[RiskFinding], meta: ContractMeta, laws: Sequence[LawArticle]
) -> list[RiskFinding]:
    """Phát hiện PENALTY chỉ dựa vào trần 8% đã hết áp dụng: bỏ. Có nêu thêm vấn đề khác: chỉ cắt
    phần nói về trần và căn cứ Điều 301, giữ phần còn lại."""
    if cap_applies(meta, laws):
        return list(findings)
    out = []
    for f in findings:
        if f.source != "LLM" or f.category != "PENALTY":
            out.append(f)
            continue
        parts = [s for s in re.split(r"(?<=[.;!?])\s+", f.explanation.strip()) if s]
        cap = [_is_cap(s) for s in parts]
        based_on_cap = bool(f.legal_basis and _CAP_BASIS.search(f.legal_basis))
        if not any(cap):
            out.append(f.model_copy(update={"legal_basis": None}) if based_on_cap else f)
            continue
        rest = [s for s, c in zip(parts, cap, strict=True) if not c and not _FOLLOW.search(s)]
        if not rest:
            continue
        update: dict = {"explanation": " ".join(rest)}
        if based_on_cap:
            update["legal_basis"] = None
        if f.suggested_text and _is_cap(f.suggested_text):
            update["suggested_text"] = None
        out.append(f.model_copy(update=update))
    return out
