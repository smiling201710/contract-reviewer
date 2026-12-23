"""Màn hình rà soát: thanh công cụ, thông tin hợp đồng (F03), QSplitter (văn bản | thẻ rủi ro)."""

from __future__ import annotations

from collections.abc import Callable
from html import escape
from pathlib import Path

from cr_shared.schemas import ContractMeta, ContractReviewResult, RiskFinding
from PySide6.QtCore import Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..ai_agent.qa_agent import Citation, QAOutcome
from ..ai_agent.review_graph import RULES_ONLY_MODEL, PipelineInput, UserQuestion
from ..context import AppContext
from ..document_engine import DocumentLoadError, ExportError
from ..services import LoadedDocument
from .chat_panel import ChatPanel
from .document_view import DocumentView
from .fluent import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    FluentIcon,
    InfoBar,
    InfoBarPosition,
    MessageBox,
    MessageBoxBase,
    PlainTextEdit,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    SegmentedWidget,
    SubtitleLabel,
)
from .risk_panel import RiskCard, RiskPanel
from .style import CATEGORY_TEXT, CONTRACT_TYPE_TEXT, STATUS_TEXT
from .workers import ChatWorker, PipelineWorker, start_in_thread

AUTO = "AUTO"
TYPE_CHOICES = [(AUTO, "Loại HĐ: tự nhận diện")] + [
    (k, f"Loại HĐ: {v}") for k, v in CONTRACT_TYPE_TEXT.items()
]
COMMERCIAL_CHOICES = [
    (AUTO, "Thương mại: tự nhận diện"),
    ("YES", "HĐ thương mại"),
    ("NO", "HĐ dân sự"),
]
ASK = "ASK"
PARTY_CHOICES = [
    (ASK, "Bên mình: hỏi khi phân tích"),
    ("A", "Bên mình: Bên A"),
    ("B", "Bên mình: Bên B"),
    ("NEUTRAL", "Bên mình: trung lập"),
]


class EditDialog(MessageBoxBase):
    def __init__(self, finding: RiskFinding, parent=None):
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel("Sửa nội dung đề xuất", self))
        self.viewLayout.addWidget(CaptionLabel(f"Trích dẫn: “{finding.exact_quote}”", self))
        self.editor = PlainTextEdit(self)
        self.editor.setPlainText(
            finding.final_text or finding.suggested_text or finding.exact_quote
        )
        self.editor.setMinimumSize(460, 140)
        self.viewLayout.addWidget(self.editor)
        self.yesButton.setText("Lưu")
        self.cancelButton.setText("Hủy")

    def text(self) -> str:
        return self.editor.toPlainText().strip()


class ConfirmMetaDialog(MessageBoxBase):
    """Interrupt của đồ thị rà soát: người dùng xác nhận loại hợp đồng / bên mình đại diện."""

    def __init__(self, question: UserQuestion, parent=None):
        super().__init__(parent)
        self.question = question
        self.viewLayout.addWidget(SubtitleLabel(question.text, self))
        for r in question.reasons:
            line = BodyLabel(f"• {r}", self)
            line.setWordWrap(True)
            self.viewLayout.addWidget(line)
        p = question.proposed
        self.type_box = _combo(self, list(CONTRACT_TYPE_TEXT.items()))
        _select(self.type_box, p.contract_type)
        self.commercial_box = _combo(self, [("YES", "HĐ thương mại"), ("NO", "HĐ dân sự")])
        _select(self.commercial_box, "YES" if p.is_commercial else "NO")
        self.party_box = _combo(
            self,
            [("A", "Bên A"), ("B", "Bên B"), ("NEUTRAL", "Trung lập (xem rủi ro cho cả hai bên)")],
        )
        _select(self.party_box, p.our_party)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        for label, w in (
            ("Loại hợp đồng", self.type_box),
            ("Tính chất", self.commercial_box),
            ("Bên mình đại diện", self.party_box),
        ):
            w.setMinimumWidth(320)
            form.addRow(BodyLabel(label, self), w)
        self.viewLayout.addLayout(form)
        self.yesButton.setText("Tiếp tục rà soát")
        self.cancelButton.setText("Hủy phân tích")

    def meta(self) -> ContractMeta:
        return self.question.proposed.model_copy(
            update={
                "contract_type": self.type_box.currentData(),
                "is_commercial": self.commercial_box.currentData() == "YES",
                "our_party": self.party_box.currentData(),
            }
        )


def _combo(parent, choices) -> ComboBox:
    box = ComboBox(parent)
    for key, text in choices:
        box.addItem(text, userData=key)
    return box


def _select(box: ComboBox, key) -> None:
    for i in range(box.count()):
        if box.itemData(i) == key:
            box.setCurrentIndex(i)
            return


class ReviewView(QWidget):
    settings_requested = Signal()
    analysis_started = Signal()
    analysis_stopped = Signal(str)  # "finished" | "cancelled" | "failed"

    def __init__(self, context: AppContext, parent=None):
        super().__init__(parent)
        self.setObjectName("reviewView")
        self.setAcceptDrops(True)
        self.ctx = context
        self.service = context.review
        self.doc: LoadedDocument | None = None
        self.session_id: int | None = None
        self.warnings: list[str] = []
        self.result: ContractReviewResult | None = None
        self._worker: PipelineWorker | None = None
        self._thread: QThread | None = None
        self._chat_worker: ChatWorker | None = None
        self.meta: ContractMeta | None = None
        self.resumable = False
        # Thay hộp thoại xác nhận (kiểm thử): nhận UserQuestion, trả ContractMeta hoặc None = hủy.
        self.question_handler: Callable[[UserQuestion], ContractMeta | None] | None = None
        # Thay hộp thoại hỏi trước khi phân tích lại (kiểm thử): nhận số rủi ro đã duyệt.
        self.confirm_restart: Callable[[int], bool] = self._ask_restart

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        root.setSpacing(10)

        bar = QHBoxLayout()
        self.title = SubtitleLabel("Rà soát hợp đồng", self)
        # tên tệp dài không được đẩy các nút ra ngoài cửa sổ; tên đầy đủ nằm ở tooltip
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.title, 1)
        self.open_btn = PushButton(FluentIcon.FOLDER, "Mở hợp đồng", self)
        self.analyze_btn = PrimaryPushButton(FluentIcon.PLAY, "Phân tích", self)
        self.resume_btn = PushButton(FluentIcon.SYNC, "Tiếp tục phân tích", self)
        self.cancel_btn = PushButton(FluentIcon.CANCEL, "Hủy", self)
        self.export_btn = PushButton(FluentIcon.SAVE_AS, "Xuất Word", self)
        for b in (
            self.open_btn,
            self.analyze_btn,
            self.resume_btn,
            self.cancel_btn,
            self.export_btn,
        ):
            bar.addWidget(b)
        root.addLayout(bar)
        for btn, key, tip in (
            (self.open_btn, "Ctrl+O", "Mở hợp đồng .docx"),
            (self.analyze_btn, "F5", "Rà soát rủi ro hợp đồng đang mở"),
            (self.export_btn, "Ctrl+E", "Tạo bản sao Word có comment, tệp gốc giữ nguyên"),
        ):
            btn.setToolTip(f"{tip} ({key})")
            QShortcut(QKeySequence(key), self, activated=btn.click)
        QShortcut(QKeySequence("F8"), self, activated=self.next_pending)

        meta = QHBoxLayout()
        self.type_box = _combo(self, TYPE_CHOICES)
        self.commercial_box = _combo(self, COMMERCIAL_CHOICES)
        self.party_box = _combo(self, PARTY_CHOICES)
        for w in (self.type_box, self.commercial_box, self.party_box):
            meta.addWidget(w)
        meta.addStretch(1)
        self.backend_label = CaptionLabel("", self)
        meta.addWidget(self.backend_label)
        self.connect_btn = PushButton(FluentIcon.CONNECT, "Kết nối máy chủ AI", self)
        self.connect_btn.clicked.connect(self.settings_requested)
        meta.addWidget(self.connect_btn)
        root.addLayout(meta)

        status = QHBoxLayout()
        self.status = CaptionLabel("Chưa mở tài liệu.", self)
        # tiêu đề điều khoản dài (hiện khi đang rà soát) không được nới rộng cửa sổ
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.progress = ProgressBar(self)
        self.progress.setFixedWidth(260)
        self.progress.setVisible(False)
        status.addWidget(self.status, 1)
        status.addWidget(self.progress)
        root.addLayout(status)
        root.addWidget(self._build_banner())

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.document_view = DocumentView(self.splitter)
        self.side = QWidget(self.splitter)
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        self.side_tabs = SegmentedWidget(self.side)
        self.side_stack = QStackedWidget(self.side)
        self.risk_panel = RiskPanel(self.side_stack)
        self.chat_panel = ChatPanel(self.side_stack)
        self.side_stack.addWidget(self.risk_panel)
        self.side_stack.addWidget(self.chat_panel)
        self.side_tabs.addItem("risks", "Rủi ro", onClick=lambda: self.show_side("risks"))
        self.side_tabs.addItem("chat", "Hỏi đáp", onClick=lambda: self.show_side("chat"))
        self.side_tabs.setCurrentItem("risks")
        side.addWidget(self.side_tabs)
        side.addWidget(self.side_stack, 1)
        self.splitter.addWidget(self.document_view)
        self.splitter.addWidget(self.side)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(10)
        root.addWidget(self.splitter, 1)

        self.open_btn.clicked.connect(self.choose_file)
        self.analyze_btn.clicked.connect(self.start_analysis)
        self.resume_btn.clicked.connect(self.resume_analysis)
        self.chat_panel.send_requested.connect(self.ask_agent)
        self.chat_panel.citation_clicked.connect(self._on_citation)
        self.chat_panel.cancel_requested.connect(self.cancel_chat)
        self.cancel_btn.clicked.connect(self.cancel_analysis)
        self.export_btn.clicked.connect(self.choose_export)
        self.document_view.finding_clicked.connect(self._on_document_clicked)
        self.risk_panel.finding_selected.connect(self._on_card_selected)
        self.risk_panel.finding_changed.connect(self._on_finding_changed)
        self.risk_panel.edit_requested.connect(self._on_edit_requested)
        self.refresh_backend_label()
        self._update_buttons()

    # ------------------------------------------------------------------ dải cảnh báo
    def _build_banner(self) -> QFrame:
        """Dải cảnh báo ở lại trên màn hình tới khi có kết quả khác."""
        self.banner = QFrame(self)
        self.banner.setObjectName("reviewBanner")
        self.banner.setStyleSheet(
            "#reviewBanner{background:#FFF4D6;border:1px solid #E5C36A;border-radius:6px}"
        )
        lay = QHBoxLayout(self.banner)
        lay.setContentsMargins(12, 6, 8, 6)
        self.banner_label = BodyLabel("", self.banner)
        self.banner_label.setWordWrap(True)
        lay.addWidget(self.banner_label, 1)
        self.banner_settings_btn = PushButton("Kiểm tra kết nối", self.banner)
        self.banner_settings_btn.clicked.connect(self.settings_requested)
        lay.addWidget(self.banner_settings_btn)
        self.banner.setVisible(False)
        return self.banner

    def _show_banner(self, warnings: list[str], *, rules_only: bool = False) -> None:
        self.banner.setVisible(bool(warnings) or rules_only)
        self.banner_settings_btn.setVisible(rules_only)
        if not warnings and not rules_only:
            return
        if rules_only:
            text = (
                "<b>Kết quả chưa đầy đủ.</b> "
                + escape(warnings[0] if warnings else "Chưa có đánh giá của AI.")
                + " Kết nối lại rồi bấm “Phân tích” để rà soát đủ."
            )
        else:
            more = f" (và {len(warnings) - 2} cảnh báo khác)" if len(warnings) > 2 else ""
            text = "<b>Cần lưu ý.</b> " + escape(" ".join(warnings[:2])) + more
        self.banner_label.setText(text)
        self.banner.setToolTip("\n".join(warnings))

    # ------------------------------------------------------------------ trạng thái
    @property
    def running(self) -> bool:
        return self._worker is not None

    def show_side(self, key: str) -> None:
        self.side_tabs.setCurrentItem(key)
        self.side_stack.setCurrentWidget(self.chat_panel if key == "chat" else self.risk_panel)

    @property
    def chatting(self) -> bool:
        return self._chat_worker is not None

    def _update_buttons(self) -> None:
        has_doc = self.doc is not None
        busy = self.running or self.chatting
        self.open_btn.setEnabled(not busy)
        self.analyze_btn.setEnabled(has_doc and not busy)
        self.resume_btn.setVisible(self.resumable and not self.running)
        self.resume_btn.setEnabled(self.resumable and not busy)
        self.cancel_btn.setVisible(self.running)
        self.cancel_btn.setEnabled(self.running)
        self.export_btn.setEnabled(
            has_doc
            and not self.running
            and bool(self.risk_panel.findings() or self.risk_panel.missing())
        )
        for w in (self.type_box, self.commercial_box, self.party_box):
            w.setEnabled(not self.running)
        if not self.chatting:
            if self.session_id is None or self.meta is None:
                self.chat_panel.set_available(
                    False, "Phân tích hợp đồng (hoặc mở phiên trong Lịch sử) để hỏi đáp."
                )
            elif self.running:
                self.chat_panel.set_available(False, "Chờ phân tích xong để hỏi đáp.")
            else:
                self.chat_panel.set_available(True)

    def refresh_backend_label(self) -> None:
        conf = self.ctx.settings.load()
        fake = conf.backend == "FAKE"
        self.backend_label.setText(
            "Đang giả lập: kết quả không dùng AI" if fake else f"Máy chủ: {conf.host_url}"
        )
        self.backend_label.setStyleSheet("color: #A15C00; font-weight: 600;" if fake else "")
        self.connect_btn.setVisible(fake)

    def _notify(self, kind: str, title: str, content: str, ms: int = 5000) -> InfoBar:
        # góc dưới trái: không che nút đóng cửa sổ, thanh công cụ hay nút trên thẻ rủi ro
        return getattr(InfoBar, kind)(
            title,
            content,
            duration=ms if kind != "error" else -1,
            position=InfoBarPosition.BOTTOM_LEFT,
            parent=self,
        )

    # ------------------------------------------------------------------ mở tài liệu
    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Mở hợp đồng", "", "Tài liệu Word (*.docx)")
        if path:
            self.open_document(path)

    def _show_document(self, doc: LoadedDocument) -> None:
        self.doc = doc
        self.result = None
        self.meta = None
        self.resumable = False
        self.warnings = []
        self.risk_panel.clear()
        self.chat_panel.clear()
        self._show_banner([])
        self.risk_panel.clause_titles = self.chat_panel.clause_titles = doc.clause_titles()
        self.document_view.set_paragraphs(doc.paragraphs, doc.heading_ids())
        self.title.setText(doc.name)
        self.title.setToolTip(doc.name)

    def open_document(self, path: str | Path) -> bool:
        if self.running:
            return False
        try:
            doc = self.service.load_document(path)
        except DocumentLoadError as exc:
            self._notify("error", "Không mở được tài liệu", str(exc))
            return False
        self._show_document(doc)
        self.session_id = None
        _select(self.type_box, AUTO)
        _select(self.commercial_box, AUTO)
        n_clauses = sum(1 for c in doc.clauses if c.clause_id != "c00")
        self.status.setText(f"{len(doc.paragraphs)} đoạn · {n_clauses} điều khoản")
        for w in doc.warnings:
            self._notify("warning", "Lưu ý", w)
        self._update_buttons()
        return True

    def open_session(self, session_id: int) -> bool:
        """Mở lại phiên đã lưu (F14) — không cần tệp gốc."""
        if self.running:
            return False
        doc, sess = self.service.open_session(session_id)
        self._show_document(doc)
        self.session_id = sess.id
        for f in sess.findings:
            self.risk_panel.add_finding(f)
        self.document_view.set_findings(self.risk_panel.findings())
        self.risk_panel.set_missing(sess.missing)
        _select(self.type_box, sess.contract_type or AUTO)
        _select(
            self.commercial_box,
            AUTO if sess.is_commercial is None else ("YES" if sess.is_commercial else "NO"),
        )
        _select(self.party_box, sess.our_party or ASK)
        if sess.contract_type is not None:
            self.meta = ContractMeta(
                contract_type=sess.contract_type,
                is_commercial=bool(sess.is_commercial),
                our_party=sess.our_party or "NEUTRAL",
            )
        for m in self.service.chat_history(sess.id):
            self.chat_panel.add_stored(m.role, m.content, m.citations)
        self.resumable = self.service.can_resume(sess.id)
        self.warnings = list(sess.warnings)
        self._show_banner(sess.warnings, rules_only=sess.model == RULES_ONLY_MODEL)
        self.status.setText(
            f"Phiên #{sess.id} · {STATUS_TEXT[sess.status]} · {len(sess.findings)} rủi ro"
            + (" · có thể chạy tiếp" if self.resumable else "")
        )
        self._update_buttons()
        return True

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if urls and urls[0].toLocalFile().lower().endswith(".docx") and not self.running:
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.open_document(event.mimeData().urls()[0].toLocalFile())

    # ------------------------------------------------------------------ phân tích
    def selected_meta(self) -> ContractMeta | None:
        ctype = self.type_box.currentData()
        party = self.party_box.currentData()
        if ctype == AUTO:
            return None
        if party == ASK:
            party = "NEUTRAL"  # tạm; đồ thị sẽ hỏi bên mình (our_party=None)
        commercial = self.commercial_box.currentData()
        is_commercial = (
            ctype in ("SERVICE", "SALE", "NDA") if commercial == AUTO else commercial == "YES"
        )
        return ContractMeta(contract_type=ctype, is_commercial=is_commercial, our_party=party)

    def _ask_restart(self, reviewed: int) -> bool:
        box = MessageBox(
            "Phân tích lại từ đầu?",
            f"Bạn đã duyệt {reviewed} rủi ro. Phân tích lại sẽ tạo danh sách mới chưa duyệt; kết "
            "quả và lựa chọn hiện tại vẫn xem lại được trong Lịch sử.",
            self.window(),
        )
        box.yesButton.setText("Phân tích lại")
        box.cancelButton.setText("Giữ kết quả này")
        return bool(box.exec())

    def start_analysis(self) -> None:
        if self.doc is None or self.running:
            return
        reviewed = sum(f.user_action != "PENDING" for f in self.risk_panel.findings())
        if reviewed and not self.confirm_restart(reviewed):
            return
        try:
            pipeline = self.service.make_pipeline(self.doc)
        except ValueError as exc:
            self._notify("error", "Chưa cấu hình máy chủ", str(exc))
            return
        conf = self.ctx.settings.load()
        self.risk_panel.clear()
        self.document_view.set_findings([])
        self.warnings = []
        self._show_banner([])
        self.result = None
        self.session_id = self.service.start_session(
            self.doc, conf.backend, conf.host_url if conf.backend == "HOST" else None
        )
        party = self.party_box.currentData()
        meta = self.selected_meta()
        inp = PipelineInput(
            self.doc.paragraphs,
            self.doc.clauses,
            meta,
            None if party == ASK else party,
        )
        self.meta = None
        self.chat_panel.clear()
        self.resumable = False
        worker = self._make_worker(pipeline, inp=inp)
        self._launch(worker, "Đang phân tích…")

    def resume_analysis(self) -> None:
        """Chạy tiếp phiên dừng giữa chừng từ checkpoint (F29)."""
        if self.doc is None or self.running or not self.resumable or self.session_id is None:
            return
        try:
            pipeline = self.service.make_pipeline(self.doc)
        except ValueError as exc:
            self._notify("error", "Chưa cấu hình máy chủ", str(exc))
            return
        self.service.reopen_session(self.session_id)
        worker = self._make_worker(pipeline, resume=True, already=self.risk_panel.findings())
        self.resumable = False
        self._launch(worker, "Đang chạy tiếp từ điểm dừng…")

    def _make_worker(self, pipeline, **kw) -> PipelineWorker:
        db = self.service.checkpoint_db
        thread_id = None
        if self.session_id is not None:
            thread_id = self.service.threads(self.session_id)[0]
        return PipelineWorker(
            pipeline,
            db_path=str(db) if db is not None and thread_id else None,
            thread_id=thread_id,
            **kw,
        )

    def _launch(self, worker: PipelineWorker, status: str) -> None:
        # Chỉ nối vào phương thức của self (QObject sống ở luồng chính) để Qt dùng queued
        # connection. Nối vào lambda sẽ thành direct connection: hàm chạy NGAY trên luồng phụ.
        worker.stage.connect(self._on_stage)
        worker.meta_ready.connect(self._on_meta)
        worker.progress.connect(self._on_progress)
        worker.findings_ready.connect(self._on_findings)
        worker.warning.connect(self._on_warning)
        worker.question.connect(self._on_question)
        worker.finished.connect(self._on_finished)
        worker.cancelled.connect(self._on_cancelled)
        worker.failed.connect(self._on_failed)
        self._worker = worker
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.status.setText(status)
        self._thread = start_in_thread(worker, self)
        self._update_buttons()
        self.analysis_started.emit()

    def cancel_analysis(self) -> None:
        if self._worker is not None:
            self.status.setText("Đang hủy…")
            self.cancel_btn.setEnabled(False)
            self._worker.cancel()

    @Slot(str)
    def _on_stage(self, stage: str) -> None:
        self.status.setText(f"{stage}…")

    @Slot(object)
    def _on_question(self, question: UserQuestion) -> None:
        """Đồ thị dừng (interrupt) để hỏi: hiện hộp thoại, gửi câu trả lời về luồng phụ."""
        if self._worker is None:
            return
        if self.question_handler is not None:
            meta = self.question_handler(question)
        else:
            dialog = ConfirmMetaDialog(question, self.window())
            meta = dialog.meta() if dialog.exec() else None
        if self._worker is None:
            return
        if meta is None:
            self.cancel_analysis()
        else:
            self._worker.answer(meta)

    @Slot(object)
    def _on_meta(self, meta: ContractMeta) -> None:
        self.meta = meta
        self.service.record_meta(self.session_id, meta)
        _select(self.type_box, meta.contract_type)
        _select(self.commercial_box, "YES" if meta.is_commercial else "NO")
        _select(self.party_box, meta.our_party)

    @Slot(int, int, str)
    def _on_progress(self, done: int, total: int, label: str) -> None:
        self.progress.setValue(int(done * 100 / max(total, 1)))
        if label:
            self.status.setText(f"Đang rà soát {done}/{total}: {label}")

    @Slot(object)
    def _on_findings(self, findings: list[RiskFinding]) -> None:
        self.service.record_findings(self.session_id, findings)
        for f in findings:
            self.risk_panel.add_finding(f)
        self.document_view.set_findings(self.risk_panel.findings())

    @Slot(str)
    def _on_warning(self, message: str) -> None:
        self.warnings.append(message)
        self._show_banner(self.warnings)

    @Slot(object)
    def _on_finished(self, result: ContractReviewResult) -> None:
        self.result = result
        self.risk_panel.set_missing(result.missing)
        self._show_banner(result.warnings, rules_only=result.model == RULES_ONLY_MODEL)
        self.service.finish_session(
            self.session_id,
            "COMPLETED",
            missing=result.missing,
            warnings=result.warnings,
            model=result.model,
            adapter_version=result.adapter_version,
            prompt_version=result.prompt_version,
        )
        self._on_stopped("finished")

    @Slot()
    def _on_cancelled(self) -> None:
        self.service.finish_session(self.session_id, "CANCELLED", warnings=self.warnings)
        self.resumable = self.service.can_resume(self.session_id)
        self._on_stopped("cancelled")

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        self.service.finish_session(
            self.session_id, "FAILED", warnings=self.warnings, error=message
        )
        self.resumable = self.service.can_resume(self.session_id)
        self._notify("error", "Phân tích thất bại", message)
        self._on_stopped("failed")

    def _on_stopped(self, how: str) -> None:
        self._worker = None
        self._thread = None
        self.progress.setVisible(False)
        n = len(self.risk_panel.findings())
        m = len(self.risk_panel.missing())
        self.status.setText(
            {
                "finished": (
                    "Mới kiểm bằng quy tắc cố định, chưa có AI: "
                    if self.result is not None and self.result.model == RULES_ONLY_MODEL
                    else "Hoàn tất: "
                )
                + f"{n} rủi ro, thiếu {m} điều khoản.",
                "cancelled": f"Đã hủy. Giữ lại {n} rủi ro đã tìm được."
                + (" Có thể chạy tiếp." if self.resumable else ""),
                "failed": "Phân tích thất bại."
                + (" Bấm “Tiếp tục phân tích” để chạy tiếp." if self.resumable else ""),
            }[how]
        )
        self._update_buttons()
        self.analysis_stopped.emit(how)

    # ------------------------------------------------------------------ duyệt (F08)
    def _on_card_selected(self, finding: RiskFinding) -> None:
        if not self.document_view.highlight(finding):
            self._notify(
                "info", "Chưa kiểm chứng", "Không tìm thấy nguyên văn trích dẫn này trong hợp đồng."
            )

    def next_pending(self) -> None:
        """F8: sang rủi ro chưa duyệt tiếp theo."""
        self.show_side("risks")
        self.risk_panel.select_next_pending()

    def _on_document_clicked(self, finding: RiskFinding) -> None:
        """Bấm vào đoạn được tô trong hợp đồng: mở thẻ rủi ro tương ứng."""
        if self.risk_panel.select(finding.finding_id) is not None:
            self.show_side("risks")
            self.document_view.mark(finding)

    def _on_finding_changed(self, finding: RiskFinding) -> None:
        self.service.record_action(self.session_id, finding)
        self.document_view.set_findings(self.risk_panel.findings())
        self._update_buttons()

    def _on_edit_requested(self, card: RiskCard) -> None:
        dialog = EditDialog(card.finding, self.window())
        if dialog.exec():
            self.edit_card(card, dialog.text())

    def edit_card(self, card: RiskCard, text: str) -> None:
        if text:
            card.set_action("EDITED", text)

    def wait_for_thread(self, ms: int = 3000) -> None:
        """Dùng khi đóng cửa sổ: hủy và chờ luồng phụ dừng hẳn."""
        for worker in (self._worker, self._chat_worker):
            if worker is not None:
                worker.cancel()
        for thread in (self._thread, getattr(self, "_chat_thread", None)):
            if thread is not None:
                thread.wait(ms)

    # ------------------------------------------------------------------ hỏi đáp (F24)
    def ask_agent(self, text: str) -> bool:
        if self.doc is None or self.session_id is None or self.meta is None or self.busy:
            return False
        try:
            host = self.service.make_host()
        except ValueError as exc:
            self._notify("error", "Chưa cấu hình máy chủ", str(exc))
            return False
        snapshot = list(self.risk_panel.findings())
        ctx = self.service.qa_context(self.doc, self.meta, lambda: snapshot, None, host)
        db = self.service.checkpoint_db
        worker = ChatWorker(
            host, ctx, str(db) if db else None, self.service.threads(self.session_id)[1], text
        )
        self.chat_panel.add_user(text)
        self.service.record_chat(self.session_id, "user", text)
        worker.findings_ready.connect(self._on_agent_findings)
        worker.finished.connect(self._on_chat_done)
        worker.failed.connect(self._on_chat_failed)
        worker.cancelled.connect(self._on_chat_cancelled)
        self._chat_worker = worker
        self.chat_panel.set_busy(True)
        self._chat_thread = start_in_thread(worker, self)
        self._update_buttons()
        return True

    def cancel_chat(self) -> None:
        if self._chat_worker is not None:
            self.chat_panel.cancel_btn.setEnabled(False)
            self._chat_worker.cancel()

    @property
    def busy(self) -> bool:
        return self.running or self.chatting

    @Slot(object)
    def _on_agent_findings(self, findings: list[RiskFinding]) -> None:
        known = {f.finding_id for f in self.risk_panel.findings()}
        self._on_findings(findings)
        new = sum(f.finding_id not in known for f in findings)
        if new:
            self._notify("info", "Đề xuất mới", f"Trợ lý đề xuất {new} rủi ro mới để duyệt.")

    @Slot(object)
    def _on_chat_done(self, outcome: QAOutcome) -> None:
        if outcome.question:
            self.chat_panel.add_agent_question(outcome.question)
            self.service.record_chat(self.session_id, "question", outcome.question)
        elif outcome.answer is not None:
            self.chat_panel.add_answer(outcome.answer)
            self.service.record_chat(
                self.session_id, "assistant", outcome.answer.text, outcome.answer
            )
        self._chat_stopped()

    @Slot(str)
    def _on_chat_failed(self, message: str) -> None:
        self.chat_panel.add_error(message)
        self._chat_stopped()

    @Slot()
    def _on_chat_cancelled(self) -> None:
        self.chat_panel.add_note("Bạn đã dừng câu hỏi này.")
        self._chat_stopped()

    def _chat_stopped(self) -> None:
        self._chat_worker = None
        self._chat_thread = None
        self.chat_panel.set_busy(False)
        if self.chat_panel.waiting_question:
            self.chat_panel.status.setText("Trợ lý cần thêm thông tin: trả lời trong ô bên dưới.")
        self._update_buttons()

    def _on_citation(self, citation: Citation) -> None:
        if citation.span is not None:
            self.document_view.show_citation(citation.span)
        elif citation.clause_id and self.doc is not None:
            clause = next((c for c in self.doc.clauses if c.clause_id == citation.clause_id), None)
            if clause is not None:
                from cr_shared.schemas import Span

                first = next(
                    (p for p in self.doc.paragraphs if p.paragraph_id == clause.paragraph_ids[0]),
                    None,
                )
                if first is not None and first.text:
                    self.document_view.show_citation(
                        Span(paragraph_id=first.paragraph_id, start=0, end=len(first.text))
                    )

    # ------------------------------------------------------------------ xuất
    def choose_export(self) -> None:
        if self.doc is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất Word có comment",
            str(self.service.default_export_path(self.doc)),
            "Tài liệu Word (*.docx)",
        )
        if path:
            self.export_to(path)

    def export_to(self, path: str | Path) -> int | None:
        assert self.doc is not None
        findings = [
            f.model_copy(update={"user_action": "ACCEPTED"}) if f.user_action == "PENDING" else f
            for f in self.risk_panel.findings()
        ]  # rủi ro chưa duyệt được xuất cùng (người dùng có thể bỏ qua từng cái trước)
        try:
            n = self.service.export_word(
                self.doc,
                findings,
                path,
                missing=self.risk_panel.missing(),
                category_names=CATEGORY_TEXT,
            )
        except ExportError as exc:
            self._notify("error", "Xuất thất bại", str(exc))
            return None
        notes = [f"{n} comment → {Path(path).name}."]
        pending = sum(
            f.user_action == "PENDING" and f.span is not None for f in self.risk_panel.findings()
        )
        if pending:
            notes.append(f"Trong đó {pending} rủi ro bạn chưa duyệt.")
        unplaced = sum(
            f.span is None and f.user_action != "IGNORED" for f in self.risk_panel.findings()
        )
        if unplaced:
            notes.append(f"{unplaced} rủi ro chưa rõ vị trí không có trong tệp.")
        if self.risk_panel.missing():
            notes.append(
                f"{len(self.risk_panel.missing())} điều khoản thiếu ghi ở comment đầu tài liệu."
            )
        bar = self._notify("success", "Đã xuất", "\n".join(notes), ms=15000)
        open_btn = PushButton(FluentIcon.VIEW, "Mở tệp", bar)
        open_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).resolve())))
        )
        bar.addWidget(open_btn)
        return n
