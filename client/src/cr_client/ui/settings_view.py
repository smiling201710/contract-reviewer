"""Cài đặt kết nối máy chủ suy luận: chế độ, địa chỉ, token (keyring), chứng chỉ CA, song song."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtWidgets import QFileDialog, QFormLayout, QHBoxLayout, QVBoxLayout, QWidget

from ..context import AppContext
from ..services import ConnectionSettings
from .fluent import (
    BodyLabel,
    CaptionLabel,
    ComboBox,
    DoubleSpinBox,
    FluentIcon,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    PasswordLineEdit,
    PrimaryPushButton,
    PushButton,
    SpinBox,
    SubtitleLabel,
)
from .workers import AsyncWorker, start_in_thread

BACKENDS = [
    ("FAKE", "Giả lập (không cần máy chủ, không có mô hình)"),
    ("HOST", "Máy chủ suy luận nội bộ"),
]


FORM_WIDTH = 760


class SettingsView(QWidget):
    saved = Signal()
    health_checked = Signal(bool, str)

    def __init__(self, context: AppContext, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsView")
        self.ctx = context
        self._worker: AsyncWorker | None = None
        self._thread: QThread | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 16, 24, 16)
        root.addWidget(SubtitleLabel("Cài đặt kết nối", self))
        note = CaptionLabel(
            "Hợp đồng chỉ được gửi tới máy chủ nội bộ, từng điều khoản một. "
            "Địa chỉ ngoài localhost bắt buộc HTTPS. Token lưu trong "
            "Windows Credential Manager, không lưu trong cơ sở dữ liệu.",
            self,
        )
        note.setWordWrap(True)
        root.addWidget(note)

        form = QFormLayout()
        self.backend = ComboBox(self)
        for key, text in BACKENDS:
            self.backend.addItem(text, userData=key)
        self.url = LineEdit(self)
        self.url.setPlaceholderText("https://may-chu-noi-bo:8443")
        self.client_id = LineEdit(self)
        self.token = PasswordLineEdit(self)
        self.token.setPlaceholderText("Để trống = giữ token đã lưu")
        ca_row = QHBoxLayout()
        self.ca_cert = LineEdit(self)
        self.ca_cert.setPlaceholderText("Chứng chỉ CA của máy chủ (.pem) — dùng cho TLS tự ký")
        self.ca_btn = PushButton(FluentIcon.FOLDER, "Chọn…", self)
        ca_row.addWidget(self.ca_cert, 1)
        ca_row.addWidget(self.ca_btn)
        self.concurrency = SpinBox(self)
        self.concurrency.setRange(1, 8)
        self.fake_latency = DoubleSpinBox(self)
        self.fake_latency.setRange(0.0, 10.0)
        self.fake_latency.setSingleStep(0.1)
        form.addRow("Chế độ", self.backend)
        form.addRow("Địa chỉ máy chủ", self.url)
        form.addRow("Mã máy khách", self.client_id)
        form.addRow("Token truy cập", self.token)
        self.ca_box = QWidget(self)
        ca_row.setContentsMargins(0, 0, 0, 0)
        self.ca_box.setLayout(ca_row)
        form.addRow("Chứng chỉ CA", self.ca_box)
        form.addRow("Số yêu cầu song song", self.concurrency)
        form.addRow("Độ trễ giả lập (giây/điều khoản)", self.fake_latency)
        self.form = form
        form_box = QWidget(self)
        form_box.setLayout(form)
        form.setContentsMargins(0, 8, 0, 0)
        form.setVerticalSpacing(10)
        form_box.setMaximumWidth(FORM_WIDTH)
        root.addWidget(form_box)
        self.token_state = CaptionLabel("", self)
        root.addWidget(self.token_state)

        buttons = QHBoxLayout()
        self.test_btn = PushButton(FluentIcon.CONNECT, "Kiểm tra kết nối", self)
        self.save_btn = PrimaryPushButton(FluentIcon.SAVE, "Lưu", self)
        buttons.addWidget(self.save_btn)
        buttons.addWidget(self.test_btn)
        buttons.addStretch(1)
        root.addLayout(buttons)
        self.health_state = BodyLabel("", self)  # kết quả kiểm tra gần nhất, không tự ẩn
        self.health_state.setWordWrap(True)
        root.addWidget(self.health_state)
        root.addStretch(1)

        self.backend.currentIndexChanged.connect(lambda _i: self._update_rows())
        self.ca_btn.clicked.connect(self._choose_ca)
        self.save_btn.clicked.connect(self.save)
        self.test_btn.clicked.connect(self.test_connection)
        self.load()

    def _update_rows(self) -> None:
        """Chỉ hiện các ô có tác dụng với chế độ đang chọn."""
        host = self.backend.currentData() == "HOST"
        for w in (self.url, self.client_id, self.token, self.ca_box):
            self.form.setRowVisible(w, host)
        self.form.setRowVisible(self.fake_latency, not host)
        self.token_state.setVisible(host)

    def load(self) -> None:
        s = self.ctx.settings.load()
        for i in range(self.backend.count()):
            if self.backend.itemData(i) == s.backend:
                self.backend.setCurrentIndex(i)
        self.url.setText(s.host_url)
        self.client_id.setText(s.client_id)
        self.ca_cert.setText(s.ca_cert)
        self.concurrency.setValue(s.concurrency)
        self.fake_latency.setValue(s.fake_latency)
        self.token.clear()
        has = self.ctx.settings.has_token(s.client_id)
        self.token_state.setText("Đã lưu token cho mã máy khách này." if has else "Chưa có token.")
        self._update_rows()

    def current(self) -> ConnectionSettings:
        return ConnectionSettings(
            backend=self.backend.currentData(),
            host_url=self.url.text().strip(),
            client_id=self.client_id.text().strip() or "desktop-01",
            ca_cert=self.ca_cert.text().strip(),
            concurrency=self.concurrency.value(),
            fake_latency=self.fake_latency.value(),
        )

    def _notify(self, kind: str, title: str, content: str) -> None:
        getattr(InfoBar, kind)(
            title, content, duration=5000, position=InfoBarPosition.BOTTOM_LEFT, parent=self
        )

    def _choose_ca(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Chứng chỉ CA", "", "Chứng chỉ (*.pem *.crt)")
        if path:
            self.ca_cert.setText(path)

    def save(self) -> bool:
        try:
            token = self.token.text().strip() or None
            self.ctx.settings.save(self.current(), token)
        except ValueError as exc:
            self._notify("error", "Không lưu được", str(exc))
            return False
        self.load()
        self._notify("success", "Đã lưu", "Cài đặt kết nối đã được lưu.")
        self.saved.emit()
        return True

    def test_connection(self) -> None:
        if self._worker is not None:
            return
        try:
            host = self.ctx.settings.make_host(self.current())
        except ValueError as exc:
            self._notify("error", "Không kiểm tra được", str(exc))
            return

        async def check():
            try:
                return await host.health()
            finally:
                await host.aclose()

        self._worker = AsyncWorker(check)
        self._worker.finished.connect(self._on_health)
        self._worker.failed.connect(self._on_health_failed)
        self.test_btn.setEnabled(False)
        self._show_health("Đang kiểm tra kết nối…", "#5F6368")
        self._thread = start_in_thread(self._worker, self)

    def _show_health(self, text: str, color: str) -> None:
        self.health_state.setText(text)
        self.health_state.setStyleSheet(f"color: {color};")

    @Slot(object)
    def _on_health(self, h) -> None:
        self._worker = None
        self.test_btn.setEnabled(True)
        msg = (
            f"API v{h.api_version} · mô hình {h.model or '?'} · embedding {h.embed_model or '?'} · "
            f"GPU {'ổn' if h.gpu_ok else 'lỗi'} · hàng đợi {h.queue_size}"
        )
        self._show_health(f"✓ Kết nối được: {msg}", "#1B7F4B" if h.gpu_ok else "#A15C00")
        self.health_checked.emit(True, msg)

    @Slot(str)
    def _on_health_failed(self, message: str) -> None:
        self._worker = None
        self.test_btn.setEnabled(True)
        self._show_health(f"✕ {message}", "#C62828")
        self.health_checked.emit(False, message)
