"""Ô hiển thị toàn văn hợp đồng (chỉ đọc) với highlight theo Span.

Mỗi đoạn là một block của QTextDocument. Span tính trên ``Paragraph.text`` (chuẩn hóa NFC,
đơn vị code point); Qt tính vị trí theo đơn vị UTF-16 và block còn có nhãn đánh số đứng trước,
nên vị trí trong ô = đầu block + độ dài nhãn + utf16_len(text[:start]).
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterable
from dataclasses import dataclass

from cr_shared.schemas import Paragraph, RiskFinding, Span
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFrameFormat,
    QTextLength,
    QTextTableFormat,
)
from PySide6.QtWidgets import QTextEdit

from ..document_engine.normalize import utf16_len
from .style import faint, strong

CITATION_COLOR = QColor("#C8F0D2")  # trích dẫn trong câu trả lời của agent
_CELL = re.compile(r"^(t\d+)r(\d+)c(\d+)p\d+$")  # ô của bảng ngoài cùng (không phải bảng lồng)


def _table_key(p: Paragraph) -> str | None:
    """Các đoạn liền nhau cùng khóa thuộc một bảng ("t03"); đoạn ngoài bảng là None."""
    m = re.match(r"t\d+", p.paragraph_id)
    return m.group(0) if m else None


@dataclass(frozen=True)
class _BlockInfo:
    block_number: int
    prefix_len: int  # đơn vị UTF-16
    text: str


class DocumentView(QTextEdit):
    finding_clicked = Signal(object)  # RiskFinding được tô tại chỗ người dùng bấm

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setObjectName("documentView")
        self.setFont(QFont("Times New Roman", 12))
        self.setPlaceholderText("Kéo-thả tệp hợp đồng .docx vào đây hoặc bấm “Mở hợp đồng”.")
        self._blocks: dict[str, _BlockInfo] = {}
        self._findings: list[RiskFinding] = []
        self._selected: RiskFinding | None = None
        self._citation: Span | None = None
        self.document().setDocumentMargin(16)
        self.setStyleSheet(
            "#documentView{background:#FFFFFF;border:1px solid #D9DCE1;border-radius:6px}"
        )

    # ------------------------------------------------------------------ nội dung
    def set_paragraphs(
        self, paragraphs: Iterable[Paragraph], headings: set[str] | None = None
    ) -> None:
        headings = headings or set()
        self.clear()
        self._blocks.clear()
        self._findings.clear()
        self._selected = None
        self._citation = None
        doc = self.document()
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        first = True
        for key, group in itertools.groupby(paragraphs, _table_key):
            items = list(group)
            if key is not None and all(_CELL.match(p.paragraph_id) for p in items):
                self._insert_table(cursor, items)
                first = True  # Qt luôn để sẵn một đoạn trống sau bảng
                continue
            for p in items:
                if not first:
                    cursor.insertBlock()
                first = False
                self._insert_paragraph(cursor, p, heading=p.paragraph_id in headings)
        cursor.endEditBlock()
        self.moveCursor(QTextCursor.MoveOperation.Start)
        self._refresh()

    def _insert_paragraph(
        self, cursor: QTextCursor, p: Paragraph, *, heading: bool = False, in_cell: bool = False
    ) -> None:
        block_fmt = QTextBlockFormat()
        block_fmt.setBottomMargin(0 if in_cell else 5)
        block_fmt.setLineHeight(118, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        nested = p.in_table and not in_cell  # bảng lồng: giữ cách hiển thị từng dòng
        if nested:
            block_fmt.setLeftMargin(28)
        if heading:
            block_fmt.setTopMargin(12)
        cursor.setBlockFormat(block_fmt)
        char_fmt = QTextCharFormat()
        char_fmt.setFontWeight(QFont.Weight.Bold if heading else QFont.Weight.Normal)
        prefix = "▏ " if nested else ""
        if p.numbering:
            prefix += p.numbering + " "
        cursor.insertText(prefix + p.text, char_fmt)
        self._blocks[p.paragraph_id] = _BlockInfo(
            cursor.block().blockNumber(), utf16_len(prefix), p.text
        )

    def _insert_table(self, cursor: QTextCursor, items: list[Paragraph]) -> None:
        """Vẽ bảng đúng hàng/cột. Các ô được điền theo thứ tự đọc nên số thứ tự block đã ghi
        của ô trước không đổi khi ô sau thêm đoạn."""
        cells: dict[tuple[int, int], list[Paragraph]] = {}
        for p in items:
            m = _CELL.match(p.paragraph_id)
            cells.setdefault((int(m.group(2)), int(m.group(3))), []).append(p)
        rows = max(r for r, _ in cells) + 1
        cols = max(c for _, c in cells) + 1
        fmt = QTextTableFormat()
        fmt.setCellPadding(5)
        fmt.setCellSpacing(0)
        fmt.setBorder(1)
        fmt.setBorderCollapse(True)
        fmt.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        fmt.setBorderBrush(QBrush(QColor("#C4C8CE")))
        fmt.setTopMargin(4)
        fmt.setBottomMargin(6)
        fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
        table = cursor.insertTable(rows, cols, fmt)
        for (r, c), paras in sorted(cells.items()):
            cell = table.cellAt(r, c).firstCursorPosition()
            for i, p in enumerate(paras):
                if i:
                    cell.insertBlock()
                self._insert_paragraph(cell, p, in_cell=True)
        cursor.setPosition(table.lastPosition() + 1)

    # ------------------------------------------------------------------ vị trí
    def span_positions(self, span: Span) -> tuple[int, int] | None:
        info = self._blocks.get(span.paragraph_id)
        if info is None or span.end > len(info.text):
            return None
        block = self.document().findBlockByNumber(info.block_number)
        base = block.position() + info.prefix_len
        return base + utf16_len(info.text[: span.start]), base + utf16_len(info.text[: span.end])

    def text_at(self, span: Span) -> str:
        pos = self.span_positions(span)
        if pos is None:
            return ""
        cursor = QTextCursor(self.document())
        cursor.setPosition(pos[0])
        cursor.setPosition(pos[1], QTextCursor.MoveMode.KeepAnchor)
        return cursor.selectedText()

    # ------------------------------------------------------------------ highlight
    def set_findings(self, findings: Iterable[RiskFinding]) -> None:
        self._findings = [f for f in findings if f.span is not None]
        if self._selected is not None:  # lấy bản mới nhất của rủi ro đang chọn (vừa duyệt/sửa)
            fid = self._selected.finding_id
            self._selected = next(
                (f for f in self._findings if f.finding_id == fid and f.user_action != "IGNORED"),
                None,
            )
        self._refresh()

    def add_finding(self, finding: RiskFinding) -> None:
        if finding.span is not None:
            self._findings.append(finding)
            self._refresh()

    def highlight(self, finding: RiskFinding) -> bool:
        """Tô đậm rủi ro đang chọn và cuộn tới giữa màn hình. Trả về False nếu không có vị trí."""
        if finding.span is None or self.span_positions(finding.span) is None:
            return False
        self._selected = finding
        self._citation = None
        self._refresh()
        start, _ = self.span_positions(finding.span)
        cursor = QTextCursor(self.document())
        cursor.setPosition(start)
        self.setTextCursor(cursor)
        self.center_on(cursor)
        return True

    def mark(self, finding: RiskFinding) -> None:
        """Tô đậm rủi ro đang chọn, không cuộn (người dùng đang nhìn đúng chỗ đó)."""
        self._selected = finding
        self._citation = None
        self._refresh()

    def show_citation(self, span: Span) -> bool:
        """Tô xanh đoạn được trích trong câu trả lời của agent và cuộn tới đó."""
        pos = self.span_positions(span)
        if pos is None:
            return False
        self._citation = span
        self._refresh()
        cursor = QTextCursor(self.document())
        cursor.setPosition(pos[0])
        self.setTextCursor(cursor)
        self.center_on(cursor)
        return True

    def selected_finding(self) -> RiskFinding | None:
        return self._selected

    def finding_at(self, position: int) -> RiskFinding | None:
        """Rủi ro được tô tại vị trí ``position``; chồng nhau thì lấy đoạn ngắn nhất."""
        hits = []
        for f in self._findings:
            pos = self.span_positions(f.span) if f.user_action != "IGNORED" else None
            if pos is not None and pos[0] <= position < pos[1]:
                hits.append((pos[1] - pos[0], f))
        return min(hits, key=lambda h: h[0])[1] if hits else None

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        # đang bôi đen để sao chép thì không nhảy sang thẻ
        if event.button() != Qt.MouseButton.LeftButton or self.textCursor().hasSelection():
            return
        point = event.position().toPoint()
        point.setX(point.x() + self.horizontalScrollBar().value())
        point.setY(point.y() + self.verticalScrollBar().value())
        position = self.document().documentLayout().hitTest(point, Qt.HitTestAccuracy.ExactHit)
        finding = self.finding_at(position) if position >= 0 else None
        if finding is not None:
            self.finding_clicked.emit(finding)

    def center_on(self, cursor: QTextCursor) -> None:
        bar = self.verticalScrollBar()
        rect = self.cursorRect(cursor)
        bar.setValue(bar.value() + rect.center().y() - self.viewport().height() // 2)

    def _selection(self, span: Span, color) -> QTextEdit.ExtraSelection | None:
        pos = self.span_positions(span)
        if pos is None:
            return None
        sel = QTextEdit.ExtraSelection()
        cursor = QTextCursor(self.document())
        cursor.setPosition(pos[0])
        cursor.setPosition(pos[1], QTextCursor.MoveMode.KeepAnchor)
        sel.cursor = cursor
        sel.format.setBackground(color)
        return sel

    def _refresh(self) -> None:
        selections = []
        for f in self._findings:
            if f.user_action == "IGNORED" or f is self._selected:
                continue
            sel = self._selection(f.span, faint(f.risk_level))
            if sel is not None:
                selections.append(sel)
        citation = self._citation
        if citation is not None:
            sel = self._selection(citation, CITATION_COLOR)
            if sel is not None:
                selections.append(sel)
        if self._selected is not None and self._selected.span is not None:
            sel = self._selection(self._selected.span, strong(self._selected.risk_level))
            if sel is not None:
                sel.format.setFontUnderline(True)
                selections.append(sel)
        self.setExtraSelections(selections)
