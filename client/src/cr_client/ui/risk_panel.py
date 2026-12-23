"""Cột phải: thẻ rủi ro (Chấp nhận / Sửa / Bỏ qua), thẻ điều khoản thiếu, lọc theo mức."""

from __future__ import annotations

from collections.abc import Callable
from typing import ClassVar

from cr_shared.schemas import RISK_ORDER, MissingClause, RiskFinding
from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .fluent import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    FluentIcon,
    PushButton,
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


COPY_TEXT = "Chép đề xuất"


def copy_button(get_text: Callable[[], str | None], parent: QWidget) -> TransparentPushButton:
    """Nút chép một đoạn văn bản, đổi nhãn vài giây để báo đã chép."""
    button = TransparentPushButton(FluentIcon.COPY, COPY_TEXT, parent)
    button.setToolTip("Chép nội dung đề xuất để dán vào hợp đồng")

    def copy() -> None:
        QGuiApplication.clipboard().setText(get_text() or "")
        button.setText("Đã chép")
        QTimer.singleShot(2000, button, lambda: button.setText(COPY_TEXT))

    button.clicked.connect(copy)
    return button


class _LevelCard(CardWidget):
    """Thẻ có vạch màu theo mức rủi ro ở mép trái; thẻ đang chọn có viền đậm. Tab tới được bằng bàn
    phím, thẻ đang có con trỏ bàn phím hiện viền nét đứt."""

    def __init__(self, level: str, parent=None):
        super().__init__(parent)
        self._accent = QColor(accent(level))
        self.is_current = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def focusInEvent(self, e):
        super().focusInEvent(e)
        self.update()

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.update()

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
        if self.is_current or self.hasFocus():
            style = Qt.PenStyle.SolidLine if self.is_current else Qt.PenStyle.DashLine
            painter.setPen(QPen(self._accent, 1.5, style))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            r = self.borderRadius
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), r, r)


class RiskCard(_LevelCard):
    selected = Signal(object)
    action_changed = Signal(object)
    edit_requested = Signal(object)  # màn hình rà soát mở hộp thoại sửa

    def __init__(self, finding: RiskFinding, parent=None, clause_title: str = ""):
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
        self.clause_label = CaptionLabel(clause_title, self)
        self.clause_label.setStyleSheet("color: #5F6368;")
        self.clause_label.setWordWrap(True)
        self.clause_label.setVisible(bool(clause_title))
        lay.addWidget(self.clause_label)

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
        self.legal_label = CaptionLabel("", self)
        self.legal_label.setWordWrap(True)
        lay.addWidget(self.legal_label)
        self.suggestion_label = BodyLabel("", self)
        self.suggestion_label.setWordWrap(True)
        lay.addWidget(self.suggestion_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        self.copy_btn = copy_button(self.proposal, self)
        buttons.addWidget(self.copy_btn)
        buttons.addStretch(1)
        self.accept_btn = TransparentPushButton("Chấp nhận", self)
        self.edit_btn = TransparentPushButton("Sửa", self)
        self.ignore_btn = TransparentPushButton("Bỏ qua", self)
        self.undo_btn = TransparentPushButton("Hoàn tác", self)
        self.undo_btn.setToolTip("Đưa rủi ro này về trạng thái chờ duyệt")
        self.accept_btn.setToolTip("Đưa vào tệp Word xuất ra (phím C khi đang chọn thẻ)")
        self.edit_btn.setToolTip("Sửa nội dung đề xuất rồi chấp nhận (phím S)")
        self.ignore_btn.setToolTip("Không đưa vào tệp Word (phím B)")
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
        legal = self.finding.legal_basis
        self.legal_label.setText(f"Căn cứ: {legal}" if legal else "")
        self.legal_label.setVisible(bool(legal) and action != "IGNORED")
        self._refresh_suggestion()

    def proposal(self) -> str | None:
        edited = self.finding.user_action == "EDITED"
        return self.finding.final_text if edited else self.finding.suggested_text

    def update_finding(self, finding: RiskFinding) -> None:
        """Phát hiện trùng vừa được gộp vào: mức và căn cứ có thể đổi, lựa chọn của người dùng giữ
        nguyên."""
        self.finding = self.finding.model_copy(
            update={"risk_level": finding.risk_level, "legal_basis": finding.legal_basis}
        )
        self._accent = QColor(accent(finding.risk_level))
        self.level_label.setText(f"● {RISK_TEXT[finding.risk_level]}")
        self.level_label.setStyleSheet(f"color: {accent(finding.risk_level)};")
        self._refresh_state()
        self.update()

    def keyPressEvent(self, e: QKeyEvent):
        key = e.key()
        if e.modifiers() not in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        ):
            super().keyPressEvent(e)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.selected.emit(self.finding)
        elif key == Qt.Key.Key_C and self.finding.user_action != "ACCEPTED":
            self.set_action("ACCEPTED")
        elif key == Qt.Key.Key_S:
            self.edit_requested.emit(self)
        elif key == Qt.Key.Key_B and self.finding.user_action != "IGNORED":
            self.set_action("IGNORED")
        else:
            super().keyPressEvent(e)

    def _refresh_suggestion(self) -> None:
        text = self.proposal()
        prefix = "Nội dung đã sửa" if self.finding.user_action == "EDITED" else "Đề xuất"
        self.suggestion_label.setText(f"{prefix}: {text}" if text else "")
        shown = bool(text) and self.finding.user_action != "IGNORED"
        self.suggestion_label.setVisible(shown)
        self.copy_btn.setVisible(shown)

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
            t = BodyLabel(f"Gợi ý bổ sung: {missing.template_text}", self)
            t.setWordWrap(True)
            lay.addWidget(t)
            self.copy_btn = copy_button(lambda: missing.template_text, self)
            lay.addWidget(self.copy_btn, 0, Qt.AlignmentFlag.AlignLeft)


class RiskPanel(QWidget):
    finding_selected = Signal(object)
    finding_changed = Signal(object)
    edit_requested = Signal(object)

    FILTERS: ClassVar[dict[str, str]] = {
        "all": "Tất cả",
        "PENDING": "Chưa duyệt",
        "HIGH": "Cao",
        "MEDIUM": "TB",
        "LOW": "Thấp",
        "MISSING": "Thiếu",
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("riskPanel")
        self._cards: list[RiskCard] = []
        self._missing_cards: list[MissingCard] = []
        self._filter = "all"
        self.clause_titles: dict[str, str] = {}  # mã điều khoản -> tiêu đề, hiện trên thẻ

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 0, 0, 0)
        state = QHBoxLayout()
        self.summary = StrongBodyLabel("Chưa có kết quả", self)
        state.addWidget(self.summary)
        self.review_state = CaptionLabel("", self)
        state.addWidget(self.review_state, 1)
        self.next_btn = PushButton(FluentIcon.DOWN, "Chưa duyệt kế tiếp", self)
        self.next_btn.setToolTip("Chọn rủi ro chưa duyệt tiếp theo và cuộn tới đoạn đó (F8)")
        self.next_btn.clicked.connect(self.select_next_pending)
        state.addWidget(self.next_btn)
        lay.addLayout(state)
        self.filter_bar = SegmentedWidget(self)
        for key, text in self.FILTERS.items():
            self.filter_bar.addItem(key, text, onClick=lambda k=key: self.set_filter(k))
        self.filter_bar.setCurrentItem("all")
        self.filter_bar.widget("MEDIUM").setToolTip("Mức trung bình")
        self.filter_bar.widget("MISSING").setToolTip("Điều khoản nên có mà hợp đồng không có")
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
        """Thêm thẻ; mã đã có thì cập nhật thẻ đó (phát hiện trùng được gộp thêm)."""
        for card in self._cards:
            if card.finding.finding_id == finding.finding_id:
                card.update_finding(finding)
                self._place(card)
                return card
        card = RiskCard(finding, self._host, self.clause_titles.get(finding.clause_id, ""))
        card.selected.connect(self._on_card_selected)
        card.action_changed.connect(self.finding_changed)
        card.action_changed.connect(lambda _f: self._update_summary())
        card.edit_requested.connect(self.edit_requested)
        self._place(card)
        return card

    def _place(self, card: RiskCard) -> None:
        """Giữ thứ tự: mức cao trước, cùng mức thì theo thứ tự xuất hiện."""
        if card in self._cards:
            self._cards.remove(card)
            self._list.removeWidget(card)
        order = RISK_ORDER[card.finding.risk_level]
        index = sum(1 for c in self._cards if RISK_ORDER[c.finding.risk_level] <= order)
        self._cards.insert(index, card)
        self._list.insertWidget(index, card)
        card.setVisible(self._matches(card))
        self._update_summary()

    def _matches(self, card: RiskCard) -> bool:
        f = card.finding
        if self._filter == "PENDING":
            # thẻ đang chọn vẫn hiện sau khi duyệt để còn kịp hoàn tác
            return f.user_action == "PENDING" or card.is_current
        return self._filter in ("all", f.risk_level)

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

    def select_next_pending(self) -> RiskCard | None:
        """Chọn rủi ro chưa duyệt kế tiếp sau thẻ đang chọn (hết danh sách thì quay lại đầu)."""
        at = next((i for i, c in enumerate(self._cards) if c.is_current), -1)
        order = self._cards[at + 1 :] + self._cards[: at + 1]
        # ưu tiên mức đang lọc
        waiting = [c for c in order if c.finding.user_action == "PENDING"]
        card = next((c for c in waiting if not c.isHidden()), waiting[0] if waiting else None)
        if card is None:
            return None
        self.select(card.finding.finding_id)
        if self._filter == "PENDING":
            self.set_filter("PENDING")
        card.setFocus(Qt.FocusReason.OtherFocusReason)
        self.finding_selected.emit(card.finding)
        return card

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
            c.setVisible(self._matches(c))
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
        pending = sum(c.finding.user_action == "PENDING" for c in self._cards)
        numbers = {**counts, "MISSING": len(self._missing_cards), "PENDING": pending}
        for key, text in self.FILTERS.items():
            n = numbers.get(key, 0)
            self.filter_bar.setItemText(key, f"{text} ({n})" if n else text)
        self.review_state.setVisible(bool(self._cards))
        self.next_btn.setVisible(bool(self._cards))
        self.next_btn.setEnabled(pending > 0)
        if self._cards:
            done = len(self._cards) - pending
            self.review_state.setText(f"· Đã duyệt {done}/{len(self._cards)}")
        if not self._cards and not self._missing_cards:
            self.summary.setText("Chưa có kết quả")
            return
        text = f"{len(self._cards)} rủi ro"  # số theo từng mức đã nằm trên thanh lọc
        if self._missing_cards:
            text += f" · Thiếu {len(self._missing_cards)} điều khoản"
        self.summary.setText(text)


__all__ = ["MissingCard", "RiskCard", "RiskPanel"]
