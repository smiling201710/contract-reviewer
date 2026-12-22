"""Cột phải: thẻ rủi ro (Chấp nhận / Sửa / Bỏ qua), thẻ điều khoản thiếu, lọc theo mức."""

from __future__ import annotations

from typing import ClassVar

from cr_shared.schemas import RISK_ORDER, MissingClause, RiskFinding
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .fluent import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    SegmentedWidget,
    SmoothScrollArea,
    StrongBodyLabel,
    TransparentPushButton,
)
from .style import ACTION_COLORS, ACTION_TEXT, CATEGORY_TEXT, RISK_TEXT, SOURCE_TEXT, accent

EMPTY_TEXT = (
    "Mở hợp đồng .docx, chọn bên mình đại diện rồi bấm “Phân tích”.\n"
    "Các rủi ro sẽ hiện ở đây; bấm vào từng thẻ để xem đúng đoạn trong hợp đồng."
)


class _LevelCard(CardWidget):
    """Thẻ có vạch màu theo mức rủi ro ở mép trái; thẻ đang chọn có viền đậm."""

    def __init__(self, level: str, parent=None):
        super().__init__(parent)
        self._accent = QColor(accent(level))
        self.is_current = False

    def set_current(self, on: bool) -> None:
        if on != self.is_current:
            self.is_current = on
            self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._accent)
        painter.drawRoundedRect(QRectF(4, 10, 4, self.height() - 20), 2, 2)
        if self.is_current:
            painter.setPen(QPen(self._accent, 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            r = self.borderRadius
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), r, r)


class RiskCard(_LevelCard):
    selected = Signal(object)
    action_changed = Signal(object)
    edit_requested = Signal(object)  # màn hình rà soát mở hộp thoại sửa

    def __init__(self, finding: RiskFinding, parent=None):
        super().__init__(finding.risk_level, parent)
        self.finding = finding
        self.setObjectName("riskCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 10, 14, 8)
        lay.setSpacing(4)

        head = QHBoxLayout()
        self.level_label = StrongBodyLabel(f"● {RISK_TEXT[finding.risk_level]}", self)
        self.level_label.setStyleSheet(f"color: {accent(finding.risk_level)};")
        head.addWidget(self.level_label)
        head.addWidget(CaptionLabel(CATEGORY_TEXT.get(finding.category, finding.category), self))
        head.addWidget(CaptionLabel(f"· {SOURCE_TEXT[finding.source]}", self))
        head.addStretch(1)
        self.status_label = CaptionLabel("", self)
        head.addWidget(self.status_label)
        lay.addLayout(head)

        quote = BodyLabel(f"“{finding.exact_quote}”", self)
        quote.setWordWrap(True)
        lay.addWidget(quote)
        if finding.span is None:
            self.unverified_label = CaptionLabel(
                "⚠ Chưa kiểm chứng được vị trí trong văn bản "
                f"(độ khớp {finding.match_score:.0f}/100)",
                self,
            )
            self.unverified_label.setStyleSheet("color: #A15C00;")
            lay.addWidget(self.unverified_label)
        self.details: list[QWidget] = []  # thu gọn khi rủi ro đã bỏ qua
        expl = BodyLabel(finding.explanation, self)
        expl.setWordWrap(True)
        lay.addWidget(expl)
        self.details.append(expl)
        if finding.legal_basis:
            legal = CaptionLabel(f"Căn cứ: {finding.legal_basis}", self)
            legal.setWordWrap(True)
            lay.addWidget(legal)
            self.details.append(legal)
        self.suggestion_label = CaptionLabel("", self)
        self.suggestion_label.setWordWrap(True)
        lay.addWidget(self.suggestion_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.accept_btn = TransparentPushButton("Chấp nhận", self)
        self.edit_btn = TransparentPushButton("Sửa", self)
        self.ignore_btn = TransparentPushButton("Bỏ qua", self)
        self.undo_btn = TransparentPushButton("Hoàn tác", self)
        self.undo_btn.setToolTip("Đưa rủi ro này về trạng thái chờ duyệt")
        self.accept_btn.clicked.connect(lambda: self.set_action("ACCEPTED"))
        self.edit_btn.clicked.connect(lambda: self.edit_requested.emit(self))
        self.ignore_btn.clicked.connect(lambda: self.set_action("IGNORED"))
        self.undo_btn.clicked.connect(lambda: self.set_action("PENDING"))
        for b in (self.undo_btn, self.accept_btn, self.edit_btn, self.ignore_btn):
            buttons.addWidget(b)
        lay.addLayout(buttons)
        self._refresh_state()
        self.clicked.connect(lambda: self.selected.emit(self.finding))

    def _refresh_state(self) -> None:
        action = self.finding.user_action
        self.status_label.setText(ACTION_TEXT[action])
        self.status_label.setStyleSheet(f"color: {ACTION_COLORS[action]};")
        self.undo_btn.setVisible(action != "PENDING")
        self.accept_btn.setVisible(action != "ACCEPTED")
        self.ignore_btn.setVisible(action != "IGNORED")
        for w in self.details:
            w.setVisible(action != "IGNORED")
        self._refresh_suggestion()

    def _refresh_suggestion(self) -> None:
        text = (
            self.finding.final_text
            if self.finding.user_action == "EDITED"
            else self.finding.suggested_text
        )
        prefix = "Nội dung đã sửa" if self.finding.user_action == "EDITED" else "Đề xuất"
        self.suggestion_label.setText(f"{prefix}: {text}" if text else "")
        self.suggestion_label.setVisible(bool(text) and self.finding.user_action != "IGNORED")

    def set_action(self, action: str, final_text: str | None = None) -> None:
        update = {"user_action": action, "final_text": final_text if action == "EDITED" else None}
        self.finding = self.finding.model_copy(update=update)
        self._refresh_state()
        self.action_changed.emit(self.finding)


class MissingCard(_LevelCard):
    def __init__(self, missing: MissingClause, parent=None):
        super().__init__(missing.risk_level, parent)
        self.missing = missing
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 10, 14, 10)
        lay.setSpacing(4)
        head = QHBoxLayout()
        lvl = StrongBodyLabel(f"○ Thiếu điều khoản · {RISK_TEXT[missing.risk_level]}", self)
        lvl.setStyleSheet(f"color: {accent(missing.risk_level)};")
        head.addWidget(lvl)
        head.addWidget(CaptionLabel(CATEGORY_TEXT.get(missing.category, missing.category), self))
        head.addStretch(1)
        lay.addLayout(head)
        reason = BodyLabel(missing.reason, self)
        reason.setWordWrap(True)
        lay.addWidget(reason)
        if missing.template_text:
            t = CaptionLabel(f"Gợi ý bổ sung: {missing.template_text}", self)
            t.setWordWrap(True)
            lay.addWidget(t)


class RiskPanel(QWidget):
    finding_selected = Signal(object)
    finding_changed = Signal(object)
    edit_requested = Signal(object)

    FILTERS: ClassVar[dict[str, str]] = {
        "all": "Tất cả",
        "HIGH": "Cao",
        "MEDIUM": "Trung bình",
        "LOW": "Thấp",
        "MISSING": "Thiếu",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("riskPanel")
        self._cards: list[RiskCard] = []
        self._missing_cards: list[MissingCard] = []
        self._filter = "all"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 0, 0, 0)
        self.summary = StrongBodyLabel("Chưa có kết quả", self)
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.review_state = CaptionLabel("", self)
        self.review_state.setVisible(False)
        lay.addWidget(self.review_state)
        self.filter_bar = SegmentedWidget(self)
        for key, text in self.FILTERS.items():
            self.filter_bar.addItem(key, text, onClick=lambda k=key: self.set_filter(k))
        self.filter_bar.setCurrentItem("all")
        lay.addWidget(self.filter_bar)
        self.empty_label = BodyLabel(EMPTY_TEXT, self)
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet("color: #5F6368;")
        lay.addWidget(self.empty_label, 1)

        self.scroll = SmoothScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setStyleSheet("QScrollArea{border:none;background:transparent}")
        self._host = QWidget()
        self._host.setStyleSheet("background:transparent")
        self._list = QVBoxLayout(self._host)
        self._list.setContentsMargins(0, 4, 6, 4)
        self._list.setSpacing(8)
        self._list.addStretch(1)
        self.scroll.setWidget(self._host)
        lay.addWidget(self.scroll, 1)
        self._update_summary()

    # ------------------------------------------------------------------
    def clear(self) -> None:
        for card in [*self._cards, *self._missing_cards]:
            card.deleteLater()
        self._cards.clear()
        self._missing_cards.clear()
        self._update_summary()

    def add_finding(self, finding: RiskFinding) -> RiskCard:
        card = RiskCard(finding, self._host)
        card.selected.connect(self._on_card_selected)
        card.action_changed.connect(self.finding_changed)
        card.action_changed.connect(lambda _f: self._update_summary())
        card.edit_requested.connect(self.edit_requested)
        # giữ thứ tự: mức cao trước, cùng mức thì theo thứ tự xuất hiện
        index = sum(
            1
            for c in self._cards
            if RISK_ORDER[c.finding.risk_level] <= RISK_ORDER[finding.risk_level]
        )
        self._cards.insert(index, card)
        self._list.insertWidget(index, card)
        card.setVisible(self._filter in ("all", finding.risk_level))
        self._update_summary()
        return card

    def set_missing(self, missing: list[MissingClause]) -> None:
        for card in self._missing_cards:
            card.deleteLater()
        self._missing_cards = []
        for m in missing:
            card = MissingCard(m, self._host)
            self._missing_cards.append(card)
            self._list.insertWidget(self._list.count() - 1, card)
            card.setVisible(self._filter in ("all", "MISSING"))
        self._update_summary()

    def findings(self) -> list[RiskFinding]:
        return [c.finding for c in self._cards]

    def missing(self) -> list[MissingClause]:
        return [c.missing for c in self._missing_cards]

    def cards(self) -> list[RiskCard]:
        return list(self._cards)

    def _on_card_selected(self, finding: RiskFinding) -> None:
        self._mark_current(finding.finding_id)
        self.finding_selected.emit(finding)

    def _mark_current(self, finding_id: str) -> RiskCard | None:
        current = None
        for c in self._cards:
            c.set_current(c.finding.finding_id == finding_id)
            if c.is_current:
                current = c
        return current

    def select(self, finding_id: str) -> RiskCard | None:
        """Chọn thẻ của một rủi ro (bấm từ văn bản) và cuộn tới thẻ đó."""
        card = self._mark_current(finding_id)
        if card is not None:
            if card.isHidden():  # đang bị bộ lọc ẩn
                self.filter_bar.setCurrentItem("all")
                self.set_filter("all")
            # chờ bố cục tính lại rồi mới cuộn
            QTimer.singleShot(0, card, lambda: self.scroll.ensureWidgetVisible(card, 0, 24))
        return card

    def set_filter(self, key: str) -> None:
        self._filter = key
        for c in self._cards:
            c.setVisible(key in ("all", c.finding.risk_level))
        for m in self._missing_cards:
            m.setVisible(key in ("all", "MISSING"))
        self._update_empty()

    def _update_empty(self) -> None:
        """Trống hẳn thì hướng dẫn bước tiếp theo; trống do bộ lọc thì nói rõ là do bộ lọc."""
        total = len(self._cards) + len(self._missing_cards)
        shown = any(not c.isHidden() for c in [*self._cards, *self._missing_cards])
        self.empty_label.setText("Không có mục nào ở mức này." if total else EMPTY_TEXT)
        self.empty_label.setVisible(not shown)
        self.scroll.setVisible(shown)

    def _update_summary(self) -> None:
        self._update_empty()
        counts = {lv: 0 for lv in ("HIGH", "MEDIUM", "LOW")}
        for c in self._cards:
            counts[c.finding.risk_level] += 1
        numbers = {**counts, "MISSING": len(self._missing_cards)}
        for key, text in self.FILTERS.items():
            n = numbers.get(key, 0)
            self.filter_bar.setItemText(key, f"{text} ({n})" if n else text)
        self.review_state.setVisible(bool(self._cards))
        if self._cards:
            done = sum(c.finding.user_action != "PENDING" for c in self._cards)
            self.review_state.setText(f"Đã duyệt {done}/{len(self._cards)}")
        if not self._cards and not self._missing_cards:
            self.summary.setText("Chưa có kết quả")
            return
        text = (
            f"{len(self._cards)} rủi ro · Cao {counts['HIGH']} · "
            f"Trung bình {counts['MEDIUM']} · Thấp {counts['LOW']}"
        )
        if self._missing_cards:
            text += f" · Thiếu {len(self._missing_cards)} điều khoản"
        self.summary.setText(text)


__all__ = ["MissingCard", "RiskCard", "RiskPanel"]
