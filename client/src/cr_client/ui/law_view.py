"""Điều luật: đọc và tìm trong toàn văn các luật đi kèm ứng dụng (chỉ đọc, không cần mạng)."""

from __future__ import annotations

import re
from datetime import date

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QListWidgetItem, QSplitter, QVBoxLayout, QWidget

from ..ai_agent.law_search import LawIndex, fold, full_law_index
from ..knowledge import LawArticle
from .fluent import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon,
    LineEdit,
    ListWidget,
    PlainTextEdit,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
)

MAX_RESULTS = 100
MIN_MATCH = 0.1  # dưới mức này chỉ trùng vài từ thông dụng
SHORT_NAMES = {"LTM2005": "LTM", "BLDS2015": "BLDS", "BLLD2019": "BLLĐ", "SHTT2005": "SHTT"}
GONE, CHANGING, OK = "#C62828", "#A15C00", "#1B7F4B"


def state_of(a: LawArticle) -> tuple[str, str]:
    """(nhãn ngắn, màu); nhãn rỗng khi không có gì phải lưu ý."""
    if a.status == "EXPIRED":
        return "đã bãi bỏ", GONE
    if a.effective_to is not None:
        return f"hết hiệu lực sau {a.effective_to:%d/%m/%Y}", CHANGING
    if a.amended_from is not None:
        return f"sửa đổi từ {a.amended_from:%d/%m/%Y}", CHANGING
    return "", OK


class LawView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("lawView")
        self.index: LawIndex | None = None  # nạp khi mở màn hình lần đầu
        self.current: LawArticle | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        bar = QHBoxLayout()
        bar.addWidget(SubtitleLabel("Điều luật", self))
        self.law_box = ComboBox(self)
        bar.addWidget(self.law_box)
        self.query = LineEdit(self)
        self.query.setPlaceholderText("Số điều hoặc nội dung, ví dụ: 301, phạt vi phạm")
        self.query.setClearButtonEnabled(True)
        bar.addWidget(self.query, 1)
        root.addLayout(bar)
        self.count_label = CaptionLabel("", self)
        self.count_label.setWordWrap(True)
        root.addWidget(self.count_label)

        split = QSplitter(Qt.Orientation.Horizontal, self)
        self.list = ListWidget(split)
        self.list.setMinimumWidth(260)
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        detail = QWidget(split)
        box = QVBoxLayout(detail)
        box.setContentsMargins(12, 0, 0, 0)
        self.title_label = StrongBodyLabel("", detail)
        self.state_label = BodyLabel("", detail)
        self.dates_label = CaptionLabel("", detail)
        self.note_label = CaptionLabel("", detail)
        for label in (self.title_label, self.state_label, self.dates_label, self.note_label):
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            box.addWidget(label)
        self.text = PlainTextEdit(detail)
        self.text.setReadOnly(True)
        box.addWidget(self.text, 1)
        self.source_btn = PushButton(FluentIcon.LINK, "Mở nguồn chính thức", detail)
        box.addWidget(self.source_btn, 0, Qt.AlignmentFlag.AlignLeft)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setChildrenCollapsible(False)
        split.setSizes([400, 600])
        root.addWidget(split, 1)
        self.split = split
        self.empty_label = BodyLabel(
            "Không tìm thấy điều luật nào phù hợp.\nThử từ khóa ngắn hơn, chỉ gõ số điều, hoặc "
            "chọn “Tất cả các luật”.",
            self,
        )
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("color: #5F6368;")
        self.empty_label.setVisible(False)
        root.addWidget(self.empty_label, 1)

        self._timer = QTimer(self)  # chờ gõ xong mới tìm
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self.refresh)
        self.query.textChanged.connect(lambda _t: self._timer.start())
        self.law_box.currentIndexChanged.connect(lambda _i: self.refresh())
        self.list.currentItemChanged.connect(lambda item, _old: self._show_item(item))
        self.source_btn.clicked.connect(self._open_source)
        self._show(None)

    def showEvent(self, event):
        self.load()
        super().showEvent(event)

    def load(self) -> None:
        if self.index is not None:
            return
        self.index = full_law_index()
        self.law_box.blockSignals(True)
        self.law_box.addItem("Tất cả các luật", userData=None)
        for name in dict.fromkeys(a.law_name for a in self.index.articles):
            self.law_box.addItem(name, userData=name)
        self.law_box.setCurrentIndex(0)
        self.law_box.blockSignals(False)
        self.refresh()

    # ------------------------------------------------------------------ tìm và liệt kê
    def find(self) -> list[LawArticle]:
        assert self.index is not None
        law = self.law_box.currentData()
        query = self.query.text().strip()
        pool = [a for a in self.index.articles if law is None or a.law_name == law]
        if not query:
            return pool
        number = re.fullmatch(r"(?:dieu\s*)?(\d+[a-z]?)", fold(query))
        if number:  # đúng số trước, rồi tới các số bắt đầu như vậy
            exact = [a for a in pool if a.article_no == number[1]]
            return exact + [
                a for a in pool if a.article_no.startswith(number[1]) and a not in exact
            ]
        named, _unknown = self.index.mentioned(query)
        if named:
            return [a for a in named if law is None or a.law_name == law]
        hits = self.index.search(
            query,
            k=len(self.index.articles),
            min_match=MIN_MATCH,
            include_expired=True,
            by_title=True,
        )
        found = [h.article for h in hits if law is None or h.article.law_name == law][:MAX_RESULTS]
        return sorted(found, key=lambda a: a.status == "EXPIRED")  # đã bãi bỏ xếp sau

    def refresh(self) -> None:
        if self.index is None:
            return
        self._timer.stop()
        found = self.find()
        one_law = self.law_box.currentData() is not None
        keep = self.current.code if self.current else None
        self.list.blockSignals(True)
        self.list.clear()
        row = 0
        for i, a in enumerate(found):
            label, color = state_of(a)
            # nhãn hiệu lực đứng ngay sau số điều để không bị cắt khi danh sách hẹp
            short = "" if one_law else f" {SHORT_NAMES.get(a.code.split('-')[0], a.law_name)}"
            state = f" ({label})" if label else ""
            item = QListWidgetItem(f"Điều {a.article_no}{short}{state}. {a.title}")
            item.setToolTip(f"Điều {a.article_no} {a.law_name}{state}\n{a.title}")
            item.setData(Qt.ItemDataRole.UserRole, a.code)
            if label:
                item.setForeground(QColor(color))
            self.list.addItem(item)
            if a.code == keep and not self.query.text().strip():
                row = i
        if found:
            self.list.setCurrentRow(row)
        self.list.blockSignals(False)
        gone = sum(a.status == "EXPIRED" for a in found)
        self.count_label.setText(
            f"{len(found)} điều" + (f", trong đó {gone} điều đã bãi bỏ" if gone else "")
            if found
            else "Không tìm thấy điều luật nào phù hợp."
        )
        split_ok = bool(found)
        self.split.setVisible(split_ok)
        self.empty_label.setVisible(not split_ok)
        self._show_item(self.list.currentItem() if found else None)

    # ------------------------------------------------------------------ nội dung một điều
    def _show_item(self, item: QListWidgetItem | None) -> None:
        code = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        self._show(self.index.by_code[code] if self.index and code else None)

    def _show(self, a: LawArticle | None) -> None:
        self.current = a
        self.source_btn.setEnabled(bool(a and a.source_url))
        self.source_btn.setToolTip(a.source_url or "" if a else "")
        if a is None:
            for label in (self.title_label, self.state_label, self.dates_label, self.note_label):
                label.setText("")
            self.text.setPlainText("")
            return
        self.title_label.setText(f"Điều {a.article_no} {a.law_name}. {a.title}")
        self.state_label.setText(a.validity_text(date.today()))
        self.state_label.setStyleSheet(f"color: {state_of(a)[1]};")
        dates = [f"Hiệu lực từ {a.effective_from:%d/%m/%Y}"] if a.effective_from else []
        if a.effective_to:
            dates.append(f"đến hết {a.effective_to:%d/%m/%Y}")
        if a.checked_on:
            dates.append(f"đối chiếu nguồn ngày {a.checked_on:%d/%m/%Y}")
        self.dates_label.setText(", ".join(dates))
        self.note_label.setText(a.note or "")
        self.note_label.setVisible(bool(a.note))
        self.text.setPlainText(a.text)

    def _open_source(self) -> None:
        if self.current is not None and self.current.source_url:
            QDesktopServices.openUrl(QUrl(self.current.source_url))
