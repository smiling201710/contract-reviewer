"""RAG phía client: tìm quy tắc Playbook và điều luật liên quan tới từng điều khoản.

Kết hợp BM25 (từ vựng, luôn có) với tìm vector (embedding tính trên máy chủ, lưu ở sqlite-vec),
gộp bằng Reciprocal Rank Fusion. Luôn lọc trước theo loại hợp đồng. Máy chủ không trả được
embedding thì chỉ dùng BM25 (kế hoạch mục 3.3).
"""

from __future__ import annotations

import itertools
import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from cr_shared.schemas import MAX_CONTEXT_ITEMS, ContextItem

from ..knowledge import LawArticle, PlaybookRule

RRF_K = 60


@dataclass(frozen=True)
class KnowledgeItem:
    kind: str  # PLAYBOOK_RULE | LAW_ARTICLE
    item_id: int
    ref_id: str
    text: str

    def to_context(self) -> ContextItem:
        return ContextItem(kind=self.kind, ref_id=self.ref_id, text=self.text)


def knowledge_items(
    rules: Sequence[PlaybookRule],
    laws: Sequence[LawArticle],
    contract_type: str,
    on: date | None = None,
) -> list[KnowledgeItem]:
    """Quy tắc (đã chọn theo Playbook) + điều luật áp dụng cho loại hợp đồng.

    ``on``: ngày giao kết (xem ``knowledge.law_date``); bỏ điều luật không còn áp dụng ngày đó.
    """
    items = [
        KnowledgeItem("PLAYBOOK_RULE", r.id, r.ref_id, r.context_text())
        for r in rules
        if r.enabled and r.id is not None and r.in_prompt
    ]
    items += [
        KnowledgeItem("LAW_ARTICLE", a.id, a.ref_id, a.context_text(on))
        for a in laws
        if a.id is not None
        and a.applies_to(contract_type)
        and a.status != "EXPIRED"
        and (on is None or a.in_force_on(on))
    ]
    return items


def tokenize(text: str) -> list[str]:
    """Âm tiết + cặp âm tiết liền nhau (tiếng Việt: từ thường gồm 2 âm tiết)."""
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).lower())
    return words + [f"{a}_{b}" for a, b in itertools.pairwise(words)]


class BM25:
    def __init__(self, docs: Sequence[str], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.tfs = [Counter(tokenize(d)) for d in docs]
        self.lens = [sum(tf.values()) for tf in self.tfs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter[str] = Counter()
        for tf in self.tfs:
            df.update(tf.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: str) -> list[float]:
        q = tokenize(query)
        out = []
        for tf, length in zip(self.tfs, self.lens, strict=True):
            s = 0.0
            for t in q:
                f = tf.get(t)
                if f:
                    s += (
                        self.idf[t]
                        * f
                        * (self.k1 + 1)
                        / (f + self.k1 * (1 - self.b + self.b * length / self.avg))
                    )
            out.append(s)
        return out


VectorSearch = Callable[[Sequence[float], set[tuple[str, int]], int], list[tuple[str, int, float]]]


class Retriever:
    def __init__(self, items: Sequence[KnowledgeItem], vector_search: VectorSearch | None = None):
        self.items = list(items)
        self.bm25 = BM25([i.text for i in self.items])
        self.vector_search = vector_search
        self._allowed = {(i.kind, i.item_id) for i in self.items}
        self._index = {(i.kind, i.item_id): n for n, i in enumerate(self.items)}

    def search(
        self, query: str, query_vector: Sequence[float] | None = None, k: int = MAX_CONTEXT_ITEMS
    ) -> list[KnowledgeItem]:
        if not self.items:
            return []
        ranks: dict[int, float] = {}
        bm = self.bm25.scores(query)
        lexical = sorted((i for i, s in enumerate(bm) if s > 0), key=lambda i: -bm[i])
        for r, i in enumerate(lexical[: 4 * k]):
            ranks[i] = ranks.get(i, 0.0) + 1.0 / (RRF_K + r + 1)
        if query_vector is not None and self.vector_search is not None:
            for r, (kind, item_id, _sim) in enumerate(
                self.vector_search(query_vector, self._allowed, 4 * k)
            ):
                i = self._index[(kind, item_id)]
                ranks[i] = ranks.get(i, 0.0) + 1.0 / (RRF_K + r + 1)
        best = sorted(ranks, key=lambda i: -ranks[i])[:k]
        return [self.items[i] for i in best]
