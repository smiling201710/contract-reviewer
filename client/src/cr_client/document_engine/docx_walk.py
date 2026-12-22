"""Duyệt thân tài liệu WordprocessingML theo thứ tự đọc và đọc văn bản của từng run.

Dùng chung cho parser và bộ xuất comment để ``paragraph_id`` và offset luôn khớp nhau:
  * đoạn ở thân văn bản:          p0000, p0001, ...   (đếm cả đoạn trong content control)
  * đoạn trong ô bảng:            t03r02c01p00        (bảng 03, hàng 02, ô 01, đoạn 00)
  * bảng lồng trong ô:            t00r01c00t00r00c00p00
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

from docx.oxml.ns import qn
from lxml import etree

W_P, W_TBL, W_TR, W_TC, W_SDT, W_SDTCONTENT = (
    qn("w:p"),
    qn("w:tbl"),
    qn("w:tr"),
    qn("w:tc"),
    qn("w:sdt"),
    qn("w:sdtContent"),
)
W_R, W_T, W_TAB, W_BR, W_CR = qn("w:r"), qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr")
W_NBHYPHEN, W_DEL, W_MOVEFROM = qn("w:noBreakHyphen"), qn("w:del"), qn("w:moveFrom")
W_TXBX = qn("w:txbxContent")
_STOP = {W_P, W_DEL, W_MOVEFROM, W_TXBX}


@dataclass
class WalkedParagraph:
    paragraph_id: str
    element: etree._Element
    in_table: bool


@dataclass
class WalkReport:
    content_controls: int = 0
    nested_tables: int = 0


def iter_paragraphs(
    body: etree._Element, report: WalkReport | None = None
) -> Iterator[WalkedParagraph]:
    """Liệt kê mọi đoạn văn trong thân tài liệu (kể cả trong bảng), theo thứ tự xuất hiện."""
    rep = report if report is not None else WalkReport()
    counters = {"p": 0, "t": 0}

    def blocks(container: etree._Element) -> Iterator[etree._Element]:
        for child in container:
            if child.tag == W_SDT:
                rep.content_controls += 1
                content = child.find(W_SDTCONTENT)
                if content is not None:
                    yield from blocks(content)
            else:
                yield child

    def walk_table(tbl: etree._Element, prefix: str) -> Iterator[WalkedParagraph]:
        rows = [r for r in blocks(tbl) if r.tag == W_TR]
        for ri, tr in enumerate(rows):
            cells = [c for c in blocks(tr) if c.tag == W_TC]
            for ci, tc in enumerate(cells):
                cell_prefix = f"{prefix}r{ri:02d}c{ci:02d}"
                pi = ti = 0
                for el in blocks(tc):
                    if el.tag == W_P:
                        yield WalkedParagraph(f"{cell_prefix}p{pi:02d}", el, True)
                        pi += 1
                    elif el.tag == W_TBL:
                        rep.nested_tables += 1
                        yield from walk_table(el, f"{cell_prefix}t{ti:02d}")
                        ti += 1

    for el in blocks(body):
        if el.tag == W_P:
            yield WalkedParagraph(f"p{counters['p']:04d}", el, False)
            counters["p"] += 1
        elif el.tag == W_TBL:
            yield from walk_table(el, f"t{counters['t']:02d}")
            counters["t"] += 1


def paragraph_map(body: etree._Element) -> dict[str, etree._Element]:
    return {wp.paragraph_id: wp.element for wp in iter_paragraphs(body)}


# ---------------------------------------------------------------- văn bản theo run


@dataclass
class RunText:
    """Một run hiển thị và phần văn bản nó đóng góp vào đoạn: [start, end) trên văn bản gốc."""

    element: etree._Element
    start: int
    end: int
    pieces: list[tuple[etree._Element, str]] = field(default_factory=list)


def _owns(p: etree._Element, r: etree._Element) -> bool:
    """Run thuộc trực tiếp đoạn p (không nằm trong text box, đoạn lồng, hay phần đã xóa)."""
    node = r.getparent()
    while node is not None and node is not p:
        if node.tag in _STOP:
            return False
        node = node.getparent()
    return node is p


def _piece_text(child: etree._Element) -> str | None:
    tag = child.tag
    if tag == W_T:
        return child.text or ""
    if tag == W_TAB:
        return "\t"
    if tag in (W_BR, W_CR):
        return "\n"
    if tag == W_NBHYPHEN:
        return "-"
    return None


def paragraph_runs(p: etree._Element) -> list[RunText]:
    """Các run hiển thị của đoạn theo thứ tự, kèm vị trí ký tự trong văn bản gốc của đoạn."""
    result: list[RunText] = []
    pos = 0
    for r in p.iter(W_R):
        if not _owns(p, r):
            continue
        pieces = []
        for child in r:
            txt = _piece_text(child)
            if txt is not None:
                pieces.append((child, txt))
        length = sum(len(t) for _, t in pieces)
        result.append(RunText(r, pos, pos + length, pieces))
        pos += length
    return result


def paragraph_text(p: etree._Element) -> str:
    return "".join(t for run in paragraph_runs(p) for _, t in run.pieces)


def has_textbox(p: etree._Element) -> bool:
    return next(p.iter(W_TXBX), None) is not None
