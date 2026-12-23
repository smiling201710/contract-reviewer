"""Tìm và tra cứu trên toàn văn các luật (``law_full.json``), chỉ bằng BM25, ở phía client.

Các điều trích lục trong cơ sở dữ liệu (có vector) vẫn là căn cứ chính của RAG; mô-đun này phục
vụ công cụ hỏi đáp, màn hình "Điều luật" và, khi được bật, bổ sung vài điều khác cho RAG.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from cr_shared.schemas import MAX_CONTEXT_ITEMS, ContextItem

from ..knowledge import LawArticle, load_full_laws
from .rag import BM25, KnowledgeItem, tokenize

# Số chỗ tối đa trong ngữ cảnh dành cho điều luật ngoài bộ trích lục; 0 = tắt. Mặc định tắt: đo trên
# mô hình v1 (reports/finetuned_qwen35_v1_p3_*law2.json so với bản không có "law2") mức 2 không tìm
# thêm được rủi ro nào, báo thừa nhiều hơn 2 chỗ và làm lệch căn cứ pháp lý. Đo lại khi đổi mô hình.
EXTRA_LAW_SLOTS = 0
# Độ khớp = điểm BM25 / điểm cao nhất câu hỏi có thể đạt, nên không phụ thuộc độ dài điều khoản.
# Trên các hợp đồng mẫu: đúng chủ đề thường từ 0,26 trở lên, trùng từ chung chung dưới 0,24.
EXTRA_LAW_MIN_MATCH = 0.25
TITLE_WEIGHT = 1.0  # câu hỏi ngắn: tiêu đề trùng câu hỏi đáng tin hơn thân điều lặp lại nhiều lần
EXTRA_LAW_CHARS = 1200  # điều luật bổ sung dài hơn thì chỉ giữ các khoản khớp nhất
GAP = "[…]"

_CODES = "ltm2005|blds2015|blld2019|shtt2005"
_LAWS = {
    "LTM2005": r"thuong mai|ltm",
    "BLDS2015": r"dan su|blds",
    "BLLD2019": r"lao dong|blld",
    "SHTT2005": r"so huu tri tue|shtt",
}
_NUMBER = r"\d{1,3}[a-z]?\b(?!\s*%)"
_MENTION = re.compile(rf"\bdieu\s+({_NUMBER}(?:\s*(?:,|;|va|hoac)\s*{_NUMBER})*)")
_CODE = re.compile(rf"\b({_CODES})-(\d{{1,3}}[a-z]?)\b")
_FILLER = re.compile(
    r"\b(khoan|diem|cua|noi dung|quy dinh|la gi|gi|xem|tra|toan van)\b(\s+\w\b)?|\W+"
)


def fold(text: str) -> str:
    """Chữ thường, bỏ dấu, để so khớp tên luật dù gõ kiểu nào."""
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    return "".join(c for c in text if not unicodedata.combining(c))


@dataclass(frozen=True)
class LawHit:
    article: LawArticle
    match: float  # 0..1, xem EXTRA_LAW_MIN_MATCH


class LawIndex:
    def __init__(self, articles: Sequence[LawArticle]):
        self.articles = list(articles)
        self.by_code = {a.code: a for a in self.articles}
        self._bm25 = BM25(
            [f"Điều {a.article_no} {a.law_name} – {a.title}: {a.text}" for a in self.articles]
        )
        self._titles = [set(tokenize(a.title)) for a in self.articles]

    def title_bonus(self, query: str) -> dict[str, float]:
        """Mức trùng giữa tiêu đề điều luật và câu hỏi (hệ số Dice có trọng số idf)."""
        idf = self._bm25.idf
        q = {t for t in tokenize(query) if t in idf}
        q_sum = sum(idf[t] for t in q)
        out = {}
        for a, title in zip(self.articles, self._titles, strict=True):
            common = sum(idf[t] for t in title & q)
            if common:
                out[a.code] = TITLE_WEIGHT * 2 * common / (q_sum + sum(idf[t] for t in title))
        return out

    def matches(self, query: str) -> dict[str, float]:
        """Độ khớp của từng điều luật (theo mã) với ``query``."""
        bm = self._bm25
        best = sum(bm.idf.get(t, 0.0) for t in tokenize(query)) * (bm.k1 + 1)
        if not best:
            return {}
        scores = bm.scores(query)
        return {a.code: s / best for a, s in zip(self.articles, scores, strict=True) if s > 0}

    def search(
        self,
        query: str,
        *,
        contract_type: str | None = None,
        on: date | None = None,
        k: int = 4,
        min_match: float = 0.0,
        exclude: Collection[str] = (),
        include_expired: bool = False,
        by_title: bool = False,
        matches: dict[str, float] | None = None,
    ) -> list[LawHit]:
        """Các điều khớp nhất; mặc định không bao giờ trả điều đã bị bãi bỏ.

        ``by_title``: ưu tiên điều có tiêu đề trùng câu hỏi (tra cứu bằng câu ngắn).
        """
        bonus = self.title_bonus(query) if by_title else {}
        found = [
            LawHit(self.by_code[code], m)
            for code, m in (self.matches(query) if matches is None else matches).items()
            if m >= min_match
            and code not in exclude
            and self._usable(self.by_code[code], contract_type, on, include_expired)
        ]
        return sorted(found, key=lambda h: -h.match - bonus.get(h.article.code, 0.0))[:k]

    @staticmethod
    def _usable(a: LawArticle, ctype: str | None, on: date | None, expired: bool) -> bool:
        if a.status == "EXPIRED":
            return expired
        return (ctype is None or a.applies_to(ctype)) and (on is None or a.in_force_on(on))

    def mentioned(self, query: str) -> tuple[list[LawArticle], list[str]]:
        """Điều luật được nêu đích danh ("Điều 301 Luật Thương mại", "LTM2005-301").

        Trả về (điều tìm thấy, điều nêu ra nhưng không có). Câu hỏi có số điều mà không rõ luật nào
        thì chỉ tra theo số khi ngoài số điều không còn nội dung nào khác.
        """
        q = fold(query)
        codes = [f"{m[1].upper()}-{m[2]}" for m in _CODE.finditer(q)]
        for m in _MENTION.finditer(q):
            numbers = re.findall(_NUMBER, m[1])
            law = _law_near(q, m.start(), m.end())
            if law is not None:
                codes += [f"{law}-{n}" for n in numbers]
            elif not _FILLER.sub("", _MENTION.sub("", q)):
                codes += [c for n in numbers for x in _LAWS if (c := f"{x}-{n}") in self.by_code]
        codes = list(dict.fromkeys(codes))
        return (
            [self.by_code[c] for c in codes if c in self.by_code],
            [c for c in codes if c not in self.by_code],
        )


def _law_near(q: str, start: int, end: int) -> str | None:
    """Luật đi với "Điều N": sát ngay sau, sát ngay trước, rồi mới tới tên luật gần nhất."""
    for code, names in _LAWS.items():
        if re.match(rf"\s*(?:cua\s+)?(?:(?:bo\s+)?luat\s+)?(?:{names})\b", q[end:]):
            return code
    for code, names in _LAWS.items():
        if re.search(rf"\b(?:{names})(?:\s+(?:nam\s+)?\d{{4}})?[\s,:(]*$", q[:start]):
            return code
    # "Điều 301 và Điều 302 Luật Thương mại": phải ghi rõ "luật" hoặc tên viết tắt
    named = [
        (m.start(), code)
        for code, names in _LAWS.items()
        for m in re.finditer(rf"\bluat\s+(?:{names})\b|\b(?:{names.split('|')[1]})\b", q)
    ]
    after = [x for x in named if x[0] >= end]
    if after:
        return min(after)[1]
    return max(named)[1] if named else None


@lru_cache(maxsize=1)
def full_law_index() -> LawIndex:
    """Chỉ mục dùng chung, dựng một lần ở lần tìm đầu tiên (không làm chậm lúc mở ứng dụng)."""
    return LawIndex(load_full_laws())


# ---------------------------------------------------------------------- rút gọn điều luật dài
def _join(parts: Sequence[str], chosen: Collection[int]) -> str:
    out: list[str] = []
    for i, part in enumerate(parts):
        if i in chosen:
            out.append(part)
        elif not out or out[-1] != GAP:
            out.append(GAP)
    # một khoản đã rút gọn có thể tự kết thúc bằng dấu lược
    return re.sub(rf"(?:{re.escape(GAP)}\n)+(?={re.escape(GAP)})", "", "\n".join(out))


def _pick(parts: Sequence[str], query: str, limit: int, keep: set[int]) -> str:
    """Thêm dần phần khớp nhất chừng nào còn vừa ``limit``; giữ thứ tự gốc, đánh dấu chỗ bỏ."""
    scores = BM25(parts).scores(query)
    chosen = set(keep)
    for i in sorted(range(len(parts)), key=lambda i: -scores[i]):
        if len(chosen) == len(keep) or len(_join(parts, chosen | {i})) <= limit:
            chosen.add(i)
    return _join(parts, chosen)


def trim_law_text(text: str, query: str, limit: int) -> str:
    """Rút điều luật còn khoảng ``limit`` ký tự: chỉ bỏ trọn khoản, không cắt giữa câu.

    Riêng khoản tự nó đã quá dài thì bỏ bớt trọn điểm (a, b, c…) và giữ câu dẫn của khoản.
    """
    if len(text) <= limit:
        return text
    clauses = re.split(r"\n(?=\d+[a-zđ]?\. )", text)
    short = []
    for c in clauses:
        lines = c.split("\n")
        fits = len(c) <= limit or len(lines) < 3
        short.append(c if fits else _pick(lines, query, limit - 2 * len(GAP), {0}))
    if len(short) == 1:
        return short[0]
    intro = (
        {0} if not re.match(r"\d+[a-zđ]?\. ", short[0]) and len(short[0]) < limit // 3 else set()
    )
    return _pick(short, query, limit, intro)


def law_context_text(a: LawArticle, query: str, on: date | None, limit: int) -> str:
    head = len(a.context_text(on, ""))
    return a.context_text(on, trim_law_text(a.text, query, max(limit - head, 300)))


# ---------------------------------------------------------------------- bổ sung cho ngữ cảnh RAG
def with_extra_laws(
    selected: Sequence[KnowledgeItem],
    query: str,
    *,
    contract_type: str,
    on: date,
    slots: int,
    index: LawIndex | None = None,
) -> list[ContextItem]:
    """Ngữ cảnh = kết quả RAG như cũ + tối đa ``slots`` điều luật từ toàn văn, nếu khớp rõ.

    Hết chỗ thì nhường chỗ của điều luật trích lục xếp cuối, với điều kiện điều mới khớp hơn; quy
    tắc Playbook không bao giờ bị bỏ. ``slots=0``: đúng như kết quả RAG.
    """
    kept = list(selected)
    if slots <= 0:
        return [i.to_context() for i in kept]
    index = index or full_law_index()
    matches = index.matches(query)
    codes = {i.ref_id.removeprefix("law:") for i in kept if i.kind == "LAW_ARTICLE"}
    extras: list[LawArticle] = []
    for hit in index.search(
        query,
        contract_type=contract_type,
        on=on,
        k=slots,
        min_match=EXTRA_LAW_MIN_MATCH,
        exclude=codes,
        matches=matches,
    ):
        if len(kept) + len(extras) >= MAX_CONTEXT_ITEMS:
            last = next(
                (n for n in reversed(range(len(kept))) if kept[n].kind == "LAW_ARTICLE"), None
            )
            if last is None:
                break
            if matches.get(kept[last].ref_id.removeprefix("law:"), 0.0) >= hit.match:
                break
            kept.pop(last)
        extras.append(hit.article)
    return [i.to_context() for i in kept] + [
        ContextItem(
            kind="LAW_ARTICLE",
            ref_id=a.ref_id,
            text=law_context_text(a, query, on, EXTRA_LAW_CHARS),
        )
        for a in extras
    ]
