"""Lịch sử rà soát (F14): xem lại, mở lại, xóa phiên đã lưu."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..context import AppContext
from .fluent import (
    BodyLabel,
    CaptionLabel,
    FluentIcon,
    MessageBox,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
    TableWidget,
)
from .style import CONTRACT_TYPE_TEXT, STATUS_TEXT

COLUMNS = [
    "#",
    "Thời gian",
    "Tệp",
    "Loại HĐ",
    "Trạng thái",
    "Cao",
    "TB",
    "Thấp",
    "Đã duyệt",
    "Máy chủ",
]


class HistoryView(QWidget):
    open_requested = Signal(int)

    def __init__(self, context: AppContext, parent=None):
        super().__init__(parent)
        self.setObjectName("historyView")
        self.ctx = context
        # Thay hộp thoại xác nhận xóa (kiểm thử): trả True = xóa.
        self.confirm_delete: Callable[[str], bool] = self._ask_delete
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        bar = QHBoxLayout()
        bar.addWidget(SubtitleLabel("Lịch sử rà soát", self))
        bar.addStretch(1)
        self.refresh_btn = PushButton(FluentIcon.SYNC, "Làm mới", self)
        self.delete_btn = PushButton(FluentIcon.DELETE, "Xóa phiên", self)
        self.open_btn = PrimaryPushButton(FluentIcon.VIEW, "Mở lại", self)
        for b in (self.refresh_btn, self.delete_btn, self.open_btn):
            bar.addWidget(b)
        root.addLayout(bar)
        note = CaptionLabel(
            "Kết quả và bản sao hợp đồng được lưu trên máy này (thư mục dữ liệu ứng dụng); "
            "mở lại không cần tệp gốc.",
            self,
        )
        note.setWordWrap(True)
        root.addWidget(note)

        self.table = TableWidget(self)
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)
        self.empty_label = BodyLabel(
            "Chưa có phiên rà soát nào. Kết quả sẽ tự lưu ở đây sau khi phân tích hợp đồng.", self
        )
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("color: #5F6368;")
        root.addWidget(self.empty_label, 1)

        self.refresh_btn.clicked.connect(self.refresh)
        self.open_btn.clicked.connect(self._open_selected)
        self.delete_btn.clicked.connect(self._delete_selected)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self._open_selected())
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.refresh()

    def showEvent(self, event):
        self.refresh()
        super().showEvent(event)

    def refresh(self) -> None:
        chosen = self.selected_id()
        rows = self.ctx.review.history()
        self.table.setRowCount(len(rows))
        for r, s in enumerate(rows):
            values = [
                str(s.id),
                s.created_at.strftime("%d/%m/%Y %H:%M"),
                s.file_name,
                CONTRACT_TYPE_TEXT.get(s.contract_type or "", "—"),
                STATUS_TEXT.get(s.status, s.status),
                str(s.counts.get("HIGH", 0)),
                str(s.counts.get("MEDIUM", 0)),
                str(s.counts.get("LOW", 0)),
                f"{s.reviewed}/{sum(s.counts.values())}" if s.counts else "—",
                "Giả lập" if s.backend == "FAKE" else "Nội bộ",
            ]
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                item.setData(Qt.ItemDataRole.UserRole, s.id)
                self.table.setItem(r, c, item)
        for r in range(len(rows)):  # làm mới không làm mất dòng đang chọn
            if rows[r].id == chosen:
                self.table.selectRow(r)
        self.table.setVisible(bool(rows))
        self.empty_label.setVisible(not rows)
        self._update_buttons()

    def selected_id(self) -> int | None:
        items = self.table.selectedItems()
        return items[0].data(Qt.ItemDataRole.UserRole) if items else None

    def _update_buttons(self) -> None:
        has = self.selected_id() is not None
        self.open_btn.setEnabled(has)
        self.delete_btn.setEnabled(has)

    def _open_selected(self) -> None:
        sid = self.selected_id()
        if sid is not None:
            self.open_requested.emit(sid)

    def _ask_delete(self, name: str) -> bool:
        box = MessageBox(
            "Xóa phiên rà soát?",
            f"Kết quả, hội thoại và bản sao “{name}” lưu trong ứng dụng sẽ bị xóa vĩnh viễn. "
            "Tệp gốc của bạn không bị ảnh hưởng.",
            self.window(),
        )
        box.yesButton.setText("Xóa")
        box.cancelButton.setText("Giữ lại")
        return bool(box.exec())

    def _delete_selected(self) -> None:
        sid = self.selected_id()
        if sid is not None and self.confirm_delete(self.table.selectedItems()[2].text()):
            self.ctx.review.delete_session(sid)
            self.refresh()
