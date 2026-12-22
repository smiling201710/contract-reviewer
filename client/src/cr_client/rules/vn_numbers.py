"""Đọc số tiền viết bằng chữ tiếng Việt và số viết theo kiểu Việt Nam (dấu chấm ngăn nghìn)."""

from __future__ import annotations

import re
import unicodedata

DIGITS = {
    "không": 0,
    "một": 1,
    "mốt": 1,
    "hai": 2,
    "ba": 3,
    "bốn": 4,
    "tư": 4,
    "năm": 5,
    "lăm": 5,
    "nhăm": 5,
    "sáu": 6,
    "bảy": 7,
    "bẩy": 7,
    "tám": 8,
    "chín": 9,
}
SCALES = (("tỷ", 10**9), ("tỉ", 10**9), ("triệu", 10**6), ("nghìn", 1000), ("ngàn", 1000))
IGNORED = {"đồng", "chẵn", "và", "vnđ", "vnd", "bằng", "chữ", "việt", "nam"}


class NumberWordsError(ValueError):
    pass


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).lower()
    words = re.findall(r"[^\W\d_]+", text)
    return [w for w in words if w not in IGNORED]


def _below_thousand(tokens: list[str]) -> int:
    num, pending = 0, None
    for t in tokens:
        if t in DIGITS:
            pending = DIGITS[t]
        elif t == "mười":
            num += 10
        elif t == "mươi":
            num += (1 if pending is None else pending) * 10
            pending = None
        elif t == "trăm":
            num += (1 if pending is None else pending) * 100
            pending = None
        elif t in ("linh", "lẻ"):
            continue
        else:
            raise NumberWordsError(f"không hiểu từ “{t}”")
    return num + (pending or 0)


def _parse(tokens: list[str], scales=SCALES) -> int:
    if not tokens:
        return 0
    for word, value in scales:
        if word in tokens:
            # tỷ: lấy lần xuất hiện cuối ("một nghìn tỷ"); các bậc khác: lần đầu
            i = len(tokens) - 1 - tokens[::-1].index(word) if value == 10**9 else tokens.index(word)
            left = _parse(tokens[:i], scales) or 1
            rest = [s for s in scales if s[1] < value] if value != 10**9 else scales
            return left * value + _parse(tokens[i + 1 :], rest)
    return _below_thousand(tokens)


def words_to_number(text: str) -> int:
    """'Một tỷ không trăm năm mươi triệu đồng' -> 1_050_000_000.

    Ném NumberWordsError nếu không đọc được.
    """
    tokens = _tokens(text)
    if not tokens:
        raise NumberWordsError("không có chữ số nào")
    return _parse(tokens)


def parse_vn_number(text: str) -> float:
    """'1.200.000.000' -> 1200000000; '0,05' -> 0.05; '12' -> 12."""
    text = text.strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", text):
        text = text.replace(".", "")
    return float(text.replace(",", "."))
