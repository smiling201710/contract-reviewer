"""Chuẩn hóa văn bản tiếng Việt kèm bảng ánh xạ vị trí về văn bản gốc.

Văn bản trong .docx có thể ở dạng dựng sẵn (NFC) hoặc tổ hợp (NFD) tùy bộ gõ; LLM trả về NFC.
``normalize`` đưa về một dạng duy nhất để so khớp, đồng thời ghi lại mỗi ký tự sau chuẩn hóa
ứng với đoạn nào trong văn bản gốc, để bộ xuất file tìm đúng run trong XML.

Các phép biến đổi:
  * Unicode NFC
  * mọi khoảng trắng liên tiếp (space, tab, xuống dòng, NBSP...) -> một dấu cách; bỏ ở hai đầu
  * dấu nháy cong -> nháy thẳng
  * bỏ ký tự vô hình (zero-width, soft hyphen, BOM)
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

_QUOTES = {
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u201f": '"',
    "\u00ab": '"',
    "\u00bb": '"',
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
}
_INVISIBLE = {"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"}


@dataclass(frozen=True)
class NormalizedText:
    """Văn bản đã chuẩn hóa và ánh xạ vị trí.

    ``starts[i]``/``ends[i]``: ký tự thứ i sau chuẩn hóa ứng với đoạn [starts[i], ends[i]) của gốc.
    """

    text: str
    original: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def to_original(self, start: int, end: int) -> tuple[int, int]:
        """Đổi khoảng [start, end) trên văn bản chuẩn hóa sang khoảng trên văn bản gốc."""
        if not (0 <= start < end <= len(self.text)):
            raise ValueError(f"khoảng [{start}, {end}) nằm ngoài văn bản dài {len(self.text)}")
        return self.starts[start], self.ends[end - 1]


def _segments(text: str):
    """Tách thành cụm: một ký tự gốc + các dấu kết hợp theo sau (đủ cho tiếng Việt)."""
    i, n = 0, len(text)
    while i < n:
        j = i + 1
        while j < n and unicodedata.combining(text[j]):
            j += 1
        yield i, j
        i = j


def normalize(text: str) -> NormalizedText:
    out: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    pending_space: tuple[int, int] | None = None  # khoảng trắng chờ ghi (chỉ ghi nếu có chữ sau)

    for a, b in _segments(text):
        seg = text[a:b]
        if seg in _INVISIBLE:
            continue
        if seg.isspace():
            if out:  # bỏ khoảng trắng ở đầu
                pending_space = (pending_space[0], b) if pending_space else (a, b)
            continue
        if pending_space:
            out.append(" ")
            starts.append(pending_space[0])
            ends.append(pending_space[1])
            pending_space = None
        composed = unicodedata.normalize("NFC", seg)
        for ch in composed:
            out.append(_QUOTES.get(ch, ch))
            starts.append(a)
            ends.append(b)

    return NormalizedText("".join(out), text, tuple(starts), tuple(ends))


def normalize_text(text: str) -> str:
    """Chỉ lấy chuỗi đã chuẩn hóa."""
    return normalize(text).text


def utf16_len(text: str) -> int:
    """Độ dài theo đơn vị UTF-16 (Qt đếm vị trí theo đơn vị này)."""
    return len(text.encode("utf-16-le")) // 2
