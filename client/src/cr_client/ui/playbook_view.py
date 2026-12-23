"""Quản lý Playbook (F15): bật/tắt, sửa quy tắc; nhập/xuất JSON; khôi phục mặc định."""

from __future__ import annotations

import json
from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..context import AppContext
from ..knowledge import GENERAL_TYPE, Playbook, PlaybookRule
from ..services import PlaybookError
from .fluent import (
    CaptionLabel,
    ComboBox,
    FluentIcon,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    MessageBox,
    MessageBoxBase,
    PlainTextEdit,
    PushButton,
    SubtitleLabel,
    TableWidget,
)
from .style import CATEGORY_TEXT, CONTRACT_TYPE_TEXT, RISK_TEXT, SOURCE_TEXT

COLUMNS = ["Bật", "Nhóm", "Quy tắc", "Mức", "Kiểm bằng", "Điều kiện"]


def describe_params(rule: PlaybookRule) -> str:
    """Tham số của luật cứng viết thành câu; JSON đầy đủ nằm ở tooltip và hộp thoại sửa."""
    p = rule.params
    check = p.get("check")
    if check == "number_limit":
        unit = p.get("unit", "")
        parts = [f"tối đa {p['max']}{unit}"] if p.get("max") is not None else []
        if p.get("min") is not None:
            parts.append(f"tối thiểu {p['min']}{unit}")
        text = ", ".join(parts)
    elif check == "keywords":
        text = "báo khi gặp mẫu câu rủi ro"
    elif check == "required":
        text = "phải có: " + ", ".join(p.get("keywords", []))
    else:
        text = {
            "amount_words": "số tiền bằng số khớp bằng chữ",
            "cross_reference": "điều khoản được dẫn phải tồn tại",
            "party_names": "tên công ty khớp phần mở đầu",
        }.get(check, "")
    if p.get("commercial_only"):
        text += "; chỉ HĐ thương mại"
    if p.get("valid_until"):
        text += f"; ký đến {date.fromisoformat(p['valid_until']):%d/%m/%Y}"
    if p.get("valid_from"):
        text += f"; ký từ {date.fromisoformat(p['valid_from']):%d/%m/%Y}"
    return text[:1].upper() + text[1:]


class RuleDialog(MessageBoxBase):
    def __init__(self, rule: PlaybookRule, parent=None):
        super().__init__(parent)
        self.rule = rule
        self.viewLayout.addWidget(SubtitleLabel(f"Sửa quy tắc: {rule.rule_title}", self))
        form = QFormLayout()
        self.standard = PlainTextEdit(self)
        self.standard.setPlainText(rule.standard_position)
        self.fallback = PlainTextEdit(self)
        self.fallback.setPlainText(rule.fallback_position or "")
        self.severity = ComboBox(self)
        for k, v in RISK_TEXT.items():
            self.severity.addItem(v, userData=k)
        self.severity.setCurrentIndex(list(RISK_TEXT).index(rule.severity_default))
        self.legal = LineEdit(self)
        self.legal.setText(rule.legal_basis or "")
        self.legal.setCursorPosition(0)  # câu dài thì hiện phần đầu
        self.legal.setToolTip(rule.legal_basis or "")
        self.params = PlainTextEdit(self)
        self.params.setPlainText(json.dumps(rule.params, ensure_ascii=False, indent=1))
        for w in (self.standard, self.fallback, self.params):
            w.setFixedHeight(72)
        form.addRow("Quan điểm chuẩn", self.standard)
        form.addRow("Có thể chấp nhận\n(dùng làm đề xuất)", self.fallback)
        form.addRow("Mức mặc định", self.severity)
        form.addRow("Căn cứ", self.legal)
        form.addRow("Tham số kỹ thuật\n(JSON)", self.params)
        self.viewLayout.addLayout(form)
        self.widget.setMinimumWidth(620)
        self.yesButton.setText("Lưu")
        self.cancelButton.setText("Hủy")

    def edited(self) -> PlaybookRule:
        try:
            params = json.loads(self.params.toPlainText() or "{}")
        except ValueError as exc:
            raise PlaybookError(f"Tham số không phải JSON hợp lệ: {exc}") from exc
        return self.rule.model_copy(
            update={
                "standard_position": self.standard.toPlainText().strip(),
                "fallback_position": self.fallback.toPlainText().strip() or None,
                "severity_default": self.severity.currentData(),
                "legal_basis": self.legal.text().strip() or None,
                "params": params,
            }
        )


class PlaybookView(QWidget):
    changed = Signal()

    def __init__(self, context: AppContext, parent=None):
        super().__init__(parent)
        self.setObjectName("playbookView")
        self.ctx = context
        self.playbooks: list[Playbook] = []
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        bar = QHBoxLayout()
        bar.addWidget(SubtitleLabel("Playbook", self))
        self.selector = ComboBox(self)
        bar.addWidget(self.selector)
        self.version_label = CaptionLabel("", self)
        bar.addWidget(self.version_label)
        bar.addStretch(1)
        self.export_btn = PushButton(FluentIcon.SHARE, "Xuất JSON", self)
        self.import_btn = PushButton(FluentIcon.DOWNLOAD, "Nhập JSON", self)
        self.reset_btn = PushButton(FluentIcon.RETURN, "Khôi phục mặc định", self)
        self.edit_btn = PushButton(FluentIcon.EDIT, "Sửa", self)
        self.edit_btn.setToolTip("Sửa quy tắc đang chọn (hoặc nhấp đúp vào dòng)")
        self.edit_btn.setEnabled(False)
        for b in (self.edit_btn, self.export_btn, self.import_btn, self.reset_btn):
            bar.addWidget(b)
        root.addLayout(bar)
        note = CaptionLabel(
            "“Quy tắc cố định” do ứng dụng tự kiểm theo điều kiện ghi sẵn, luôn cho cùng kết quả; "
            "“AI đánh giá” do mô hình đối chiếu với quan điểm chuẩn. Playbook “Chung” áp dụng cho "
            "mọi loại hợp đồng.",
            self,
        )
        note.setWordWrap(True)
        root.addWidget(note)

        self.table = TableWidget(self)
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        self.selector.currentIndexChanged.connect(lambda _i: self._fill_table())
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.edit_row(r))
        self.table.itemSelectionChanged.connect(self._update_edit_btn)
        self.edit_btn.clicked.connect(lambda: self.edit_row(self.table.currentRow()))
        self.export_btn.clicked.connect(self._export)
        self.import_btn.clicked.connect(self._import)
        self.reset_btn.clicked.connect(self._ask_reset)
        self.reload()

    def _notify(self, kind: str, title: str, content: str) -> None:
        getattr(InfoBar, kind)(
            title, content, duration=5000, position=InfoBarPosition.BOTTOM_LEFT, parent=self
        )

    def reload(self, keep: int | None = None) -> None:
        self.playbooks = self.ctx.playbooks.list()
        current = keep if keep is not None else max(self.selector.currentIndex(), 0)
        self.selector.blockSignals(True)
        self.selector.clear()
        for pb in self.playbooks:
            kind = CONTRACT_TYPE_TEXT[pb.contract_type]
            known = pb.contract_type == GENERAL_TYPE or kind.lower() in pb.name.lower()
            self.selector.addItem(pb.name if known else f"{pb.name} ({kind})")
        self.selector.setCurrentIndex(min(current, len(self.playbooks) - 1))
        self.selector.blockSignals(False)
        self._fill_table()

    def current_playbook(self) -> Playbook | None:
        i = self.selector.currentIndex()
        return self.playbooks[i] if 0 <= i < len(self.playbooks) else None

    def _fill_table(self) -> None:
        pb = self.current_playbook()
        self._loading = True
        self.table.setRowCount(0)
        if pb is not None:
            self.version_label.setText(f"phiên bản {pb.version}")
            self.table.setRowCount(len(pb.rules))
            for r, rule in enumerate(pb.rules):
                enabled = QTableWidgetItem()
                enabled.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                enabled.setCheckState(
                    Qt.CheckState.Checked if rule.enabled else Qt.CheckState.Unchecked
                )
                enabled.setData(Qt.ItemDataRole.UserRole, rule.id)
                self.table.setItem(r, 0, enabled)
                values = [
                    CATEGORY_TEXT.get(rule.category, rule.category),
                    rule.rule_title,
                    RISK_TEXT[rule.severity_default],
                    SOURCE_TEXT[rule.check_type],
                    describe_params(rule) or f"So với: {rule.standard_position}",
                ]
                for c, v in enumerate(values, start=1):
                    cell = QTableWidgetItem(v)
                    if c == 5 and rule.params:
                        cell.setToolTip(json.dumps(rule.params, ensure_ascii=False, indent=1))
                    else:
                        cell.setToolTip(rule.standard_position)
                    self.table.setItem(r, c, cell)
        self._loading = False
        self._update_edit_btn()

    def _update_edit_btn(self) -> None:
        self.edit_btn.setEnabled(bool(self.table.selectedItems()))

    def _rule_at(self, row: int) -> PlaybookRule | None:
        pb = self.current_playbook()
        return pb.rules[row] if pb is not None and 0 <= row < len(pb.rules) else None

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._loading or item.column() != 0:
            return
        rule = self._rule_at(item.row())
        if rule is not None:
            self.ctx.playbooks.set_enabled(rule, item.checkState() == Qt.CheckState.Checked)
            self.reload(self.selector.currentIndex())
            self.changed.emit()

    def edit_row(self, row: int) -> None:
        rule = self._rule_at(row)
        if rule is None:
            return
        dialog = RuleDialog(rule, self.window())
        if dialog.exec():
            try:
                self.save_rule(dialog.edited())
            except PlaybookError as exc:
                self._notify("error", "Không lưu được", str(exc))

    def save_rule(self, rule: PlaybookRule) -> None:
        self.ctx.playbooks.update_rule(rule)
        self.reload(self.selector.currentIndex())
        self.changed.emit()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất Playbook", "playbooks.json", "JSON (*.json)"
        )
        if path:
            self.ctx.playbooks.export_json(path)
            self._notify("success", "Đã xuất", path)

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nhập Playbook", "", "JSON (*.json)")
        if path:
            self.import_from(path)

    def import_from(self, path: str) -> bool:
        try:
            self.ctx.playbooks.import_json(path)
        except PlaybookError as exc:
            self._notify("error", "Không nhập được", str(exc))
            return False
        self.reload(0)
        self.changed.emit()
        self._notify("success", "Đã nhập", "Playbook đã được thay thế; phiên bản tăng thêm 1.")
        return True

    def _ask_reset(self) -> None:
        box = MessageBox(
            "Khôi phục Playbook mặc định?",
            "Mọi quy tắc bạn đã sửa hoặc thêm sẽ bị thay thế. "
            "Hãy “Xuất JSON” trước nếu muốn giữ lại.",
            self.window(),
        )
        box.yesButton.setText("Khôi phục")
        box.cancelButton.setText("Hủy")
        if box.exec():
            self.reset_defaults()

    def reset_defaults(self) -> None:
        self.ctx.playbooks.reset_defaults()
        self.reload(0)
        self.changed.emit()
