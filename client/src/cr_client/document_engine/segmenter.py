"""Gom các đoạn văn thành điều khoản.

Mỗi tài liệu được thử lần lượt các cách nhận diện tiêu đề điều khoản; cách đầu tiên cho ra
ít nhất 2 tiêu đề được dùng cho cả tài liệu (tránh trộn lẫn kiểu “Điều 1” với danh sách 1, 2, 3
bên trong điều khoản):

  1. ``điều``    – nhãn đánh số hoặc văn bản bắt đầu bằng “Điều N” / “ĐIỀU N” / “Article N”
  2. ``heading`` – style “Heading 1” (hoặc “Heading1”, “Tiêu đề 1”)
  3. ``số``      – đoạn ngắn đánh số cấp ngoài cùng dạng “1.” / “I.”, kiểu tiêu đề (in hoa hoặc
                   không kết thúc bằng dấu câu)

Đoạn trước tiêu đề đầu tiên thành điều khoản “Phần mở đầu” (c00). Đoạn trong bảng thuộc về điều
khoản đang mở. Điều khoản quá dài được chia tại ranh giới đoạn, không cắt giữa câu.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence

from cr_shared.schemas import ClauseItem, Paragraph

# Nhận: "Điều 5." "ĐIỀU 5:" "Điều 5 –" "Điều 5" (hết dòng) "Điều 5 Phạt vi phạm"
# Không nhận: "Điều 5 của ..." (nhắc tới điều khoản giữa câu)
_DIEU_RE = re.compile(r"^(?:Điều|ĐIỀU|Article|ARTICLE)\s+(?:\d+|[IVXLC]+)\b(.*)$", re.DOTALL)
_NUM_LABEL_RE = re.compile(r"^(\d+|[IVXLC]+)[.)]?$")
_NUM_TEXT_RE = re.compile(r"^(\d+|[IVXLC]+)[.)]\s+\S")
_HEADING_STYLES = {"heading 1", "heading1", "tiêu đề 1", "title 1"}
MAX_TITLE_LEN = 160
DEFAULT_MAX_CHARS = 6000


def _heading_text(p: Paragraph) -> str:
    return p.display_text


def _is_dieu(p: Paragraph) -> bool:
    if p.in_table:
        return False
    m = _DIEU_RE.match(_heading_text(p))
    if not m:
        return False
    rest = m.group(1).lstrip()
    # sau số phải là hết dòng, dấu câu, hoặc chữ hoa (tên điều) — không phải “Điều 5 của …”
    return not rest or rest[0] in '.:-–—)"(' or rest[0].isupper()


def _is_heading_style(p: Paragraph) -> bool:
    return not p.in_table and (p.style or "").strip().lower() in _HEADING_STYLES


def _looks_like_title(text: str) -> bool:
    body = text.rstrip()
    if len(body) > MAX_TITLE_LEN:
        return False
    letters = [c for c in body if c.isalpha()]
    upper_ratio = sum(c.isupper() for c in letters) / len(letters) if letters else 0
    return upper_ratio > 0.8 or not body.endswith((".", ";", ",", ":"))


def _is_numbered_title(p: Paragraph) -> bool:
    if p.in_table:
        return False
    if p.numbering and _NUM_LABEL_RE.match(p.numbering):
        return _looks_like_title(p.text)
    if not p.numbering and _NUM_TEXT_RE.match(p.text):
        return _looks_like_title(p.text) and p.text.split(maxsplit=1)[0].rstrip(".)").isdigit()
    return False


STRATEGIES: list[tuple[str, Callable[[Paragraph], bool]]] = [
    ("điều", _is_dieu),
    ("heading", _is_heading_style),
    ("số", _is_numbered_title),
]


def detect_strategy(
    paragraphs: Sequence[Paragraph],
) -> tuple[str, Callable[[Paragraph], bool]] | None:
    for name, pred in STRATEGIES:
        if sum(1 for p in paragraphs if pred(p)) >= 2:
            return name, pred
    return None


def _make(clause_id: str, title: str, paras: list[Paragraph]) -> ClauseItem:
    return ClauseItem(
        clause_id=clause_id,
        title=title,
        paragraph_ids=[p.paragraph_id for p in paras],
        text="\n".join(p.display_text for p in paras),
    )


def _split_long(
    clause_id: str, title: str, paras: list[Paragraph], max_chars: int
) -> list[ClauseItem]:
    total = sum(len(p.display_text) + 1 for p in paras)
    if total <= max_chars or len(paras) == 1:
        return [_make(clause_id, title, paras)]
    groups: list[list[Paragraph]] = [[]]
    size = 0
    for p in paras:
        n = len(p.display_text) + 1
        if groups[-1] and size + n > max_chars:
            groups.append([])
            size = 0
        groups[-1].append(p)
        size += n
    k = len(groups)
    return [
        _make(f"{clause_id}-{i + 1}", f"{title} (phần {i + 1}/{k})", g)
        for i, g in enumerate(groups)
    ]


def segment(
    paragraphs: Sequence[Paragraph], max_chars: int = DEFAULT_MAX_CHARS
) -> list[ClauseItem]:
    paras = [p for p in paragraphs if p.display_text]
    if not paras:
        return []
    found = detect_strategy(paras)
    if found is None:  # không nhận ra cấu trúc: cả văn bản là một điều khoản
        return _split_long("c01", "Toàn văn", paras, max_chars)
    _, is_heading = found

    clauses: list[ClauseItem] = []
    current: list[Paragraph] = []
    current_title = "Phần mở đầu"
    index = 0

    def flush() -> None:
        if current:
            clauses.extend(_split_long(f"c{index:02d}", current_title, current, max_chars))

    for p in paras:
        if is_heading(p):
            flush()
            index += 1
            current = [p]
            current_title = _heading_text(p)
        else:
            current.append(p)
    flush()
    return clauses
