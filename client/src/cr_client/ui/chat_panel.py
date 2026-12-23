"""Khung hỏi đáp với agent (F24): hội thoại nhiều lượt, trích dẫn bấm được để nhảy tới văn bản."""

from __future__ import annotations

import html
import re

from PySide6.QtCore import QTimer, QUrl, Signal
from PySide6.QtWidgets import QHBoxLayout, QTextBrowser, QVBoxLayout, QWidget

from ..ai_agent.qa_agent import Citation, QAAnswer
from .fluent import CaptionLabel, FluentIcon, LineEdit, PrimaryPushButton, PushButton
from .style import TOOL_TEXT

USER_BG = "#E8F1FB"
AGENT_BG = "#F4F4F4"
ASK_BG = "#FFF4D6"

READY = "Câu trả lời kèm trích dẫn; bấm vào trích dẫn để xem trong hợp đồng."
SUGGESTIONS = (
    "Thời hạn thanh toán là bao lâu?",
    "Hợp đồng có những rủi ro gì?",
    "Căn cứ luật về mức phạt vi phạm?",
    "Rà soát lại điều khoản bảo mật",
)


_CLAUSE_REF = re.compile(r"\[(c\d{2,3})\]")


def _short(text: str, n: int = 80) -> str:
    return text if len(text) <= n else text[: max(text.rfind(" ", 0, n), n // 2)] + "…"


class ChatPanel(QWidget):
    send_requested = Signal(str)
    citation_clicked = Signal(object)  # Citation
    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("chatPanel")
        self._citations: list[Citation] = []
        self._html: list[str] = []
        self.waiting_question: str | None = None
        self.clause_titles: dict[str, str] = {}  # "c03" -> "Điều 3. Thanh toán"
        self._seconds = 0
        self._clock = QTimer(self)
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 0, 0, 0)
        self.view = QTextBrowser(self)
        self.view.setOpenLinks(False)
        self.view.setObjectName("chatView")
        font = self.view.font()
        font.setPixelSize(14)  # bằng cỡ chữ trên thẻ rủi ro
        self.view.setFont(font)
        self.view.setStyleSheet(
            "#chatView{background:#FFFFFF;border:1px solid #D9DCE1;border-radius:6px}"
        )
        self.view.setPlaceholderText(
            "Hỏi bằng tiếng Việt về hợp đồng đang mở, ví dụ: “Thời hạn thanh toán là bao lâu?”.\n"
            "Trợ lý tra trong hợp đồng, Playbook và điều luật rồi trả lời kèm trích dẫn."
        )
        self.view.anchorClicked.connect(self._on_anchor)
        lay.addWidget(self.view, 1)
        self.status = CaptionLabel(READY, self)
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.input = LineEdit(self)
        self.input.setPlaceholderText("Hỏi về hợp đồng đang mở…")
        self.input.returnPressed.connect(self._send)
        self.send_btn = PrimaryPushButton(FluentIcon.SEND, "Gửi", self)
        self.send_btn.clicked.connect(self._send)
        row.addWidget(self.input, 1)
        row.addWidget(self.send_btn)
        self.cancel_btn = PushButton(FluentIcon.CANCEL, "Dừng", self)
        self.cancel_btn.setToolTip("Dừng câu hỏi đang chạy")
        self.cancel_btn.clicked.connect(self.cancel_requested)
        self.cancel_btn.setVisible(False)
        row.addWidget(self.cancel_btn)
        lay.addLayout(row)
        self.set_available(False, "Phân tích hợp đồng (hoặc mở phiên trong Lịch sử) để hỏi đáp.")

    # ------------------------------------------------------------------ trạng thái
    def set_available(self, ok: bool, reason: str = "") -> None:
        self.input.setEnabled(ok)
        self.send_btn.setEnabled(ok)
        if reason:
            self.status.setText(reason)
        elif ok:
            self.status.setText(READY)
        self._show_suggestions()

    def set_busy(self, busy: bool) -> None:
        self.input.setEnabled(not busy)
        self.send_btn.setEnabled(not busy)
        self.send_btn.setVisible(not busy)
        self.cancel_btn.setVisible(busy)
        self.cancel_btn.setEnabled(busy)
        self._seconds = 0
        if busy:
            self._clock.start()
            self.status.setText("Trợ lý đang tra cứu…")
        else:
            self._clock.stop()
            self.status.setText(READY)

    def _tick(self) -> None:
        self._seconds += 1
        self.status.setText(f"Trợ lý đang tra cứu… {self._seconds} giây")

    def clear(self) -> None:
        self._citations.clear()
        self._html.clear()
        self.waiting_question = None
        self.view.clear()

    def _show_suggestions(self) -> None:
        """Chưa có hội thoại: gợi ý câu hỏi, bấm là gửi."""
        if self._html:
            return
        if not self.input.isEnabled():
            self.view.clear()
            return
        items = "".join(
            f'<p style="margin:6px 0"><a href="ask:{i}">{html.escape(q)}</a></p>'
            for i, q in enumerate(SUGGESTIONS)
        )
        self.view.setHtml(f"<p><b>Bạn có thể hỏi</b></p>{items}")

    # ------------------------------------------------------------------ hiển thị
    def _bubble(self, who: str, body: str, bg: str) -> None:
        self._html.append(
            f'<table width="100%" cellpadding="8" style="margin-bottom:6px">'
            f'<tr><td style="background:{bg}"><b>{who}</b><br>{body}</td></tr></table>'
        )
        self.view.setHtml("".join(self._html))
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def add_user(self, text: str) -> None:
        self._bubble("Bạn", html.escape(text), USER_BG)

    def add_agent_question(self, text: str) -> None:
        self.waiting_question = text
        self._bubble("Trợ lý hỏi lại", html.escape(text), ASK_BG)
        self.status.setText("Trợ lý cần thêm thông tin: trả lời trong ô bên dưới.")

    def add_error(self, text: str) -> None:
        self._bubble("Lỗi", html.escape(text), "#FDE2E1")

    def add_note(self, text: str) -> None:
        self._bubble("Đã dừng", html.escape(text), AGENT_BG)

    def _named(self, text: str) -> str:
        """Mã điều khoản nội bộ "[c03]" → tên điều khoản trong hợp đồng."""
        return _CLAUSE_REF.sub(lambda m: f"[{self._title(m.group(1))}]", text)

    def _title(self, clause_id: str) -> str:
        return self.clause_titles.get(clause_id) or clause_id

    def add_answer(self, answer: QAAnswer) -> None:
        self.waiting_question = None
        body = html.escape(self._named(answer.text)).replace("\n", "<br>")
        links = []
        for c in answer.citations:
            n = len(self._citations)
            self._citations.append(c)
            if c.span is not None:
                label = (
                    f"“{html.escape(_short(c.quote))}”"
                    if c.quote
                    else html.escape(self._title(c.clause_id or ""))
                )
                links.append(f'<a href="cite:{n}">[{len(links) + 1}] {label}</a>')
            elif c.quote:
                links.append(
                    f'<span style="color:#A15C00">[{len(links) + 1}] chưa kiểm chứng: '
                    f"“{html.escape(_short(c.quote))}”</span>"
                )
            elif c.clause_id:
                label = html.escape(self._title(c.clause_id))
                links.append(f'<a href="cite:{n}">[{len(links) + 1}] {label}</a>')
        if links:
            body += "<br><small>" + "<br>".join(links) + "</small>"
        if answer.partial:
            body += (
                '<br><span style="color:#A15C00">⚠ Trợ lý chưa đọc hết phần liên quan: '
                f"{html.escape('; '.join(answer.partial))}. Hãy hỏi cụ thể hơn hoặc tự đọc "
                "phần còn lại.</span>"
            )
        if answer.tools:
            body += (
                f'<br><small style="color:#5F6368">{answer.steps} bước tra cứu: '
                f"{html.escape(', '.join(TOOL_TEXT.get(t, t) for t in answer.tools))}</small>"
            )
        self._bubble("Trợ lý", body, ASK_BG if answer.gave_up else AGENT_BG)

    def add_stored(self, role: str, content: str, citations: list[dict]) -> None:
        if role == "user":
            self.add_user(content)
        elif role == "question":
            self.add_agent_question(content)
        else:
            self.add_answer(
                QAAnswer(text=content, citations=[Citation.model_validate(c) for c in citations])
            )

    # ------------------------------------------------------------------ sự kiện
    def _send(self) -> None:
        text = self.input.text().strip()
        if not text or not self.send_btn.isEnabled():
            return
        self.input.clear()
        self.send_requested.emit(text)

    def _on_anchor(self, url: QUrl) -> None:
        raw = url.toString()
        if raw.startswith("cite:"):
            idx = int(raw[5:])
            if 0 <= idx < len(self._citations):
                self.citation_clicked.emit(self._citations[idx])
        elif raw.startswith("ask:") and self.send_btn.isEnabled():
            self.send_requested.emit(SUGGESTIONS[int(raw[4:])])

    def citations(self) -> list[Citation]:
        return list(self._citations)
