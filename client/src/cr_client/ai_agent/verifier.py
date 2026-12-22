"""Kiểm chứng trích dẫn (F06): đổi ``exact_quote`` mô hình trả về thành Span trên văn bản thật.

Mô hình có thể trích sai (viết hoa, mất dấu, thêm bớt chữ) hoặc bịa hẳn. Thứ tự:
1. Khớp chính xác sau chuẩn hóa (NFC, khoảng trắng, nháy) — match_score 100.
2. Khớp không phân biệt hoa thường — 99.
3. Khớp mờ (RapidFuzz partial_ratio_alignment) trên chữ đã bỏ dấu, căn lại về ranh giới từ;
   đạt ngưỡng (mặc định 90) mới gắn Span. Khớp nhờ bỏ dấu tối đa 97 điểm.
Bắt buộc: các con số trong trích dẫn phải trùng khít con số ở vùng khớp ("phạt 16%" không bao
giờ được gắn vào "phạt 15%") — sai một con số là sai bản chất điều khoản.
Không đạt: finding giữ ``span=None`` — giao diện gắn nhãn "chưa kiểm chứng", không highlight.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from cr_shared.schemas import ClauseItem, Paragraph, Span
from rapidfuzz import fuzz

from ..document_engine.normalize import normalize_text

VERIFY_THRESHOLD = 90.0
FOLDED_MAX = 97.0
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


_LABEL = re.compile(r"^\s*(?:Điều\s+\d+[.:]?|\d+(?:\.\d+)*\.?|[a-zđ]\))\s+", re.IGNORECASE)


def strip_label(line: str) -> str:
    """Bỏ nhãn đánh số ở đầu ("Điều 3.", "3.1.", "a)"): nhãn do Word sinh, không nằm trong
    văn bản của đoạn nên trích dẫn kèm nhãn sẽ không khớp."""
    return _LABEL.sub("", line, count=1).strip()


def numbers(text: str) -> list[str]:
    return _NUMBER.findall(text)


@dataclass(frozen=True)
class Verification:
    span: Span | None
    score: float
    matched_text: str | None

    @property
    def verified(self) -> bool:
        return self.span is not None


def _fold(text: str) -> str:
    """Bỏ dấu + chữ thường (giữ đúng độ dài từng ký tự để offset không lệch)."""
    out = []
    for ch in text:
        base = unicodedata.normalize("NFD", ch)[0]
        out.append("d" if base in "đĐ" else base.lower())
    return "".join(out)


def _snap(text: str, start: int, end: int) -> tuple[int, int]:
    """Mở rộng [start, end) ra ranh giới từ gần nhất và bỏ khoảng trắng/dấu câu ở hai đầu."""
    while start > 0 and text[start - 1].isalnum() and text[start].isalnum():
        start -= 1
    while end < len(text) and end > 0 and text[end - 1].isalnum() and text[end].isalnum():
        end += 1
    while start < end and not text[start].isalnum() and text[start] not in "\"'(“":
        start += 1
    while end > start and text[end - 1] in " ,;:":
        end -= 1
    return start, end


class QuoteVerifier:
    def __init__(self, threshold: float = VERIFY_THRESHOLD):
        self.threshold = threshold

    def locate(
        self, quote: str, clause: ClauseItem, paragraphs: dict[str, Paragraph]
    ) -> Verification:
        q = normalize_text(quote)
        if not q:
            return Verification(None, 0.0, None)
        paras = [paragraphs[pid] for pid in clause.paragraph_ids if pid in paragraphs]

        for p in paras:  # 1. khớp chính xác
            i = p.text.find(q)
            if i >= 0:
                return Verification(
                    Span(paragraph_id=p.paragraph_id, start=i, end=i + len(q)), 100.0, q
                )
        lq = q.lower()
        for p in paras:  # 2. khác hoa thường
            i = p.text.lower().find(lq)
            if i >= 0 and len(p.text.lower()) == len(p.text):
                return Verification(
                    Span(paragraph_id=p.paragraph_id, start=i, end=i + len(q)),
                    99.0,
                    p.text[i : i + len(q)],
                )

        best: tuple[float, Paragraph, int, int] | None = None
        fq = _fold(q)
        for p in paras:  # 3. khớp mờ trên chữ đã bỏ dấu
            if not p.text:
                continue
            al = fuzz.partial_ratio_alignment(fq, _fold(p.text), score_cutoff=0)
            if al is None:
                continue
            # độ dài vùng khớp lệch quá nhiều so với trích dẫn thì phạt điểm
            ratio = min(al.dest_end - al.dest_start, len(q)) / max(
                al.dest_end - al.dest_start, len(q), 1
            )
            score = al.score * (0.5 + 0.5 * ratio) if len(p.text) >= len(q) else al.score * ratio
            if best is None or score > best[0]:
                best = (score, p, al.dest_start, al.dest_end)
        if best is None:
            return Verification(None, 0.0, None)
        score, p, s, e = best
        if score < self.threshold:
            return Verification(None, round(score, 1), None)
        s, e = _snap(p.text, s, e)
        if e <= s or numbers(p.text[s:e]) != numbers(q):
            return Verification(None, round(min(score, self.threshold - 1), 1), None)
        return Verification(
            Span(paragraph_id=p.paragraph_id, start=s, end=e),
            round(min(score, FOLDED_MAX), 1),
            p.text[s:e],
        )
