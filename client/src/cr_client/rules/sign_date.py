"""Nhận diện ngày giao kết hợp đồng từ phần mở đầu (code thuần, không cần LLM).

Hợp đồng Việt Nam thường ghi "Hôm nay, ngày 15 tháng 3 năm 2026, tại ..." hoặc dòng
"Hà Nội, ngày 15 tháng 03 năm 2026" ở đầu văn bản. Ngày này quyết định văn bản luật áp dụng
(điều khoản chuyển tiếp áp dụng pháp luật tại thời điểm giao kết).

Chỉ đọc vài đoạn đầu và chỉ nhận ngày hợp lệ; không chắc thì trả ``None`` để chương trình
dùng ngày hôm nay.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from datetime import date

from cr_shared.schemas import Paragraph

HEAD_PARAGRAPHS = 25  # ngày ký nằm ở phần mở đầu, trước điều khoản đầu tiên
MIN_YEAR, MAX_YEAR = 1990, 2100

_WORDS = re.compile(r"ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})", re.IGNORECASE)
_NUMERIC = re.compile(r"ngày\s+(\d{1,2})\s*[/.-]\s*(\d{1,2})\s*[/.-]\s*(\d{4})", re.IGNORECASE)
_TODAY = re.compile(r"hôm\s+nay", re.IGNORECASE)
_ARTICLE = re.compile(r"^\s*(?:Điều|ĐIỀU)\s+\d+")
# ngày không phải ngày ký: ngày sinh, ngày cấp giấy tờ, ngày hiệu lực của văn bản được viện dẫn
_NOT_SIGNING = re.compile(
    r"(?:sinh|cấp|ban hành|thông qua|hiệu lực|có giá trị|đăng ký|thành lập)[^,.;]{0,20}$"
    r"|\d+/\d{4}/[\wĐđ-]+[^,.;]{0,20}$",  # "Luật số 36/2005/QH11 ngày ..."
    re.IGNORECASE,
)
_CITATION = re.compile(r"^[\s\-–•]*căn\s+cứ", re.IGNORECASE)  # "Căn cứ Bộ luật Dân sự ..."


def _dates(text: str) -> list[tuple[int, date]]:
    out: list[tuple[int, date]] = []
    for pattern in (_WORDS, _NUMERIC):
        for m in pattern.finditer(text):
            if _NOT_SIGNING.search(text[max(0, m.start() - 40) : m.start()]):
                continue
            d, mth, y = (int(g) for g in m.groups())
            if not MIN_YEAR <= y <= MAX_YEAR:
                continue
            try:
                out.append((m.start(), date(y, mth, d)))
            except ValueError:
                continue
    return sorted(out)


def detect_signed_on(paragraphs: Sequence[Paragraph]) -> date | None:
    """Ngày giao kết ghi ở phần mở đầu; ưu tiên câu "Hôm nay, ngày ...".

    Không có câu "Hôm nay" thì lấy ngày đầu tiên trước Điều 1 (thường là dòng địa danh, ngày
    tháng dưới quốc hiệu).
    """
    first: date | None = None
    for p in paragraphs[:HEAD_PARAGRAPHS]:
        text = unicodedata.normalize("NFC", p.text)
        if _ARTICLE.match(text):
            break
        if _CITATION.match(text):
            continue
        found = _dates(text)
        if not found:
            continue
        today = _TODAY.search(text)
        if today is not None:
            after = [d for pos, d in found if pos >= today.start()]
            if after:
                return after[0]
        if first is None:
            first = found[0][1]
    return first
