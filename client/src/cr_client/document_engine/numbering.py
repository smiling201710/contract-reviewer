"""Tính nhãn đánh số tự động của Word ("Điều 5.", "5.2.", "a)") từ numbering.xml.

Word không lưu nhãn trong văn bản; mỗi đoạn chỉ có ``w:numPr`` (numId, ilvl), trực tiếp hoặc
kế thừa từ style. Lớp ``NumberingResolver`` mô phỏng bộ đếm của Word theo thứ tự đọc:
  * bộ đếm gắn với abstractNum (các num cùng abstractNum đánh số nối tiếp nhau);
  * ``lvlOverride/startOverride`` của một num đặt lại cấp đó khi num được dùng lần đầu;
  * tăng một cấp thì các cấp sâu hơn bắt đầu lại;
  * ``isLgl`` ép mọi cấp hiển thị dạng số thập phân.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from docx.oxml.ns import qn
from lxml import etree

_W_VAL = qn("w:val")


def _val(el: etree._Element | None, default: str | None = None) -> str | None:
    if el is None:
        return default
    return el.get(_W_VAL, default)


@dataclass
class Level:
    start: int = 1
    num_fmt: str = "decimal"
    lvl_text: str = ""
    is_lgl: bool = False


@dataclass
class _Num:
    abstract_id: str
    start_overrides: dict[int, int] = field(default_factory=dict)
    level_overrides: dict[int, Level] = field(default_factory=dict)


def _to_roman(n: int) -> str:
    pairs = [
        (1000, "M"),
        (900, "CM"),
        (500, "D"),
        (400, "CD"),
        (100, "C"),
        (90, "XC"),
        (50, "L"),
        (40, "XL"),
        (10, "X"),
        (9, "IX"),
        (5, "V"),
        (4, "IV"),
        (1, "I"),
    ]
    out = []
    for value, sym in pairs:
        while n >= value:
            out.append(sym)
            n -= value
    return "".join(out)


def _to_letters(n: int) -> str:
    # Word: a..z, aa..zz, aaa...
    if n <= 0:
        return ""
    letter = chr(ord("a") + (n - 1) % 26)
    return letter * ((n - 1) // 26 + 1)


def format_number(n: int, fmt: str) -> str:
    if fmt in (
        "decimal",
        "decimalEnclosedParen",
        "decimalEnclosedFullstop",
        "ordinal",
        "cardinalText",
        "ordinalText",
        "vietnameseCounting",
    ):
        return str(n)
    if fmt == "decimalZero":
        return f"{n:02d}"
    if fmt == "lowerLetter":
        return _to_letters(n)
    if fmt == "upperLetter":
        return _to_letters(n).upper()
    if fmt == "lowerRoman":
        return _to_roman(n).lower()
    if fmt == "upperRoman":
        return _to_roman(n)
    if fmt == "none":
        return ""
    return str(n)


def _bullet_text(text: str) -> str:
    # Ký tự bullet thường là ký tự riêng của font Symbol/Wingdings (vùng Private Use)
    if not text or any(0xF000 <= ord(c) <= 0xF0FF for c in text):
        return "•"
    return text


def _parse_level(lvl: etree._Element) -> Level:
    return Level(
        start=int(_val(lvl.find(qn("w:start")), "1") or 1),
        num_fmt=_val(lvl.find(qn("w:numFmt")), "decimal") or "decimal",
        lvl_text=_val(lvl.find(qn("w:lvlText")), "") or "",
        is_lgl=lvl.find(qn("w:isLgl")) is not None,
    )


class NumberingResolver:
    def __init__(self, numbering_el: etree._Element | None, styles_el: etree._Element | None):
        self._abstract: dict[str, dict[int, Level]] = {}
        self._nums: dict[str, _Num] = {}
        self._style_numpr: dict[str, tuple[str | None, int | None]] = {}
        self._style_based_on: dict[str, str] = {}
        self._counters: dict[str, dict[int, int]] = {}
        self._used_nums: set[str] = set()
        if numbering_el is not None:
            self._load_numbering(numbering_el)
        if styles_el is not None:
            self._load_styles(styles_el)

    # ------------------------------------------------------------------ nạp định nghĩa
    def _load_numbering(self, root: etree._Element) -> None:
        for an in root.iter(qn("w:abstractNum")):
            aid = an.get(qn("w:abstractNumId"))
            self._abstract[aid] = {
                int(lvl.get(qn("w:ilvl"), "0")): _parse_level(lvl)
                for lvl in an.findall(qn("w:lvl"))
            }
            # numStyleLink: abstractNum trỏ sang style định nghĩa danh sách — giữ đơn giản, bỏ qua
        for num in root.iter(qn("w:num")):
            nid = num.get(qn("w:numId"))
            aid = _val(num.find(qn("w:abstractNumId")))
            if nid is None or aid is None:
                continue
            entry = _Num(abstract_id=aid)
            for ov in num.findall(qn("w:lvlOverride")):
                ilvl = int(ov.get(qn("w:ilvl"), "0"))
                so = ov.find(qn("w:startOverride"))
                if so is not None:
                    entry.start_overrides[ilvl] = int(_val(so, "1") or 1)
                lvl = ov.find(qn("w:lvl"))
                if lvl is not None:
                    entry.level_overrides[ilvl] = _parse_level(lvl)
            self._nums[nid] = entry

    def _load_styles(self, root: etree._Element) -> None:
        for st in root.iter(qn("w:style")):
            sid = st.get(qn("w:styleId"))
            based = st.find(qn("w:basedOn"))
            if based is not None:
                self._style_based_on[sid] = _val(based)
            ppr = st.find(qn("w:pPr"))
            numpr = ppr.find(qn("w:numPr")) if ppr is not None else None
            if numpr is not None:
                num_id = _val(numpr.find(qn("w:numId")))
                ilvl_s = _val(numpr.find(qn("w:ilvl")))
                self._style_numpr[sid] = (num_id, int(ilvl_s) if ilvl_s is not None else None)

    # ------------------------------------------------------------------ tra cứu
    def _style_chain_numpr(self, style_id: str | None) -> tuple[str | None, int | None]:
        num_id: str | None = None
        ilvl: int | None = None
        seen: set[str] = set()
        while style_id and style_id not in seen:
            seen.add(style_id)
            s_num, s_lvl = self._style_numpr.get(style_id, (None, None))
            num_id = num_id if num_id is not None else s_num
            ilvl = ilvl if ilvl is not None else s_lvl
            style_id = self._style_based_on.get(style_id)
        return num_id, ilvl

    def numpr_of(self, p: etree._Element) -> tuple[str | None, int]:
        ppr = p.find(qn("w:pPr"))
        num_id: str | None = None
        ilvl: int | None = None
        style_id = None
        if ppr is not None:
            style_id = _val(ppr.find(qn("w:pStyle")))
            numpr = ppr.find(qn("w:numPr"))
            if numpr is not None:
                num_id = _val(numpr.find(qn("w:numId")))
                ilvl_s = _val(numpr.find(qn("w:ilvl")))
                ilvl = int(ilvl_s) if ilvl_s is not None else None
        if num_id is None or ilvl is None:
            s_num, s_lvl = self._style_chain_numpr(style_id)
            num_id = num_id if num_id is not None else s_num
            ilvl = ilvl if ilvl is not None else s_lvl
        return num_id, ilvl or 0

    def _level(self, num: _Num, ilvl: int) -> Level | None:
        if ilvl in num.level_overrides:
            return num.level_overrides[ilvl]
        return self._abstract.get(num.abstract_id, {}).get(ilvl)

    # ------------------------------------------------------------------ đếm
    def label_for(self, p: etree._Element) -> str | None:
        """Nhãn đánh số của đoạn (có cập nhật bộ đếm).

        Gọi đúng một lần cho mỗi đoạn, theo thứ tự đọc.
        """
        num_id, ilvl = self.numpr_of(p)
        if not num_id or num_id == "0" or num_id not in self._nums:
            return None
        num = self._nums[num_id]
        level = self._level(num, ilvl)
        if level is None:
            return None
        counters = self._counters.setdefault(num.abstract_id, {})

        if num_id not in self._used_nums:
            self._used_nums.add(num_id)
            for lv, start in num.start_overrides.items():
                counters[lv] = start - 1  # lần dùng đầu tiên: bắt đầu lại từ startOverride
                for deeper in [k for k in counters if k > lv]:
                    del counters[deeper]

        counters[ilvl] = counters[ilvl] + 1 if ilvl in counters else level.start
        for deeper in [k for k in counters if k > ilvl]:
            del counters[deeper]

        if level.num_fmt == "bullet":
            return _bullet_text(level.lvl_text)

        text = level.lvl_text
        for k in range(9):
            token = f"%{k + 1}"
            if token not in text:
                continue
            lv = self._level(num, k) or Level()
            value = counters.get(k, lv.start)
            fmt = "decimal" if level.is_lgl else lv.num_fmt
            text = text.replace(token, format_number(value, fmt))
        return text.strip() or None
