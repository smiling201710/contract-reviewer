"""Cài đặt kết nối máy chủ suy luận: chế độ, địa chỉ, token (keyring), chứng chỉ CA, chứng chỉ
máy khách (mTLS), song song. Kiểm tra kết nối hiện cả hạn token."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtWidgets import QFileDialog, QFormLayout, QHBoxLayout, QVBoxLayout, QWidget

from ..context import AppContext
from ..services import ConnectionSettings
from ..storage import protect
from .fluent import (
    BodyLabel,
    CaptionLabel,
    CheckBox,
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
TOKEN_WARN_DAYS = 14


def token_expiry_text(expires: date | None, today: date | None = None) -> tuple[str, bool]:
    """(mô tả hạn token, có cần cảnh báo) từ giá trị máy chủ báo về."""
    if expires is None:
        return "", False
    if expires == date.max:
        return "token không hết hạn", False
    left = (expires - (today or date.today())).days
    if left <= TOKEN_WARN_DAYS:
        days = max(left, 0)
        return f"token hết hạn {expires:%d/%m/%Y} (còn {days} ngày) — xin quản trị token mới", True
    return f"token còn hạn tới {expires:%d/%m/%Y}", False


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
        cert_row = QHBoxLayout()
        self.client_cert = LineEdit(self)
        self.client_cert.setPlaceholderText("Chỉ khi máy chủ bật mTLS: <mã máy>.crt")
        self.client_key = LineEdit(self)
        self.client_key.setPlaceholderText("<mã máy>.key")
        self.cert_btn = PushButton(FluentIcon.FOLDER, "Chọn…", self)
        cert_row.addWidget(self.client_cert, 3)
        cert_row.addWidget(self.client_key, 2)
        cert_row.addWidget(self.cert_btn)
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
        self.cert_box = QWidget(self)
        cert_row.setContentsMargins(0, 0, 0, 0)
        self.cert_box.setLayout(cert_row)
        form.addRow("Chứng chỉ máy khách", self.cert_box)
        form.addRow("Số yêu cầu song song", self.concurrency)
        self.qa_full = CheckBox("Đọc sẵn cả hợp đồng để trả lời nhanh hơn", self)
        self.qa_full.setToolTip(
            "Bật: AI đọc luật, Playbook và cả hợp đồng một lần, các câu sau trả lời ngay.\n"
            "Tắt: AI tra từng điều khoản cho mỗi câu hỏi. Hợp đồng quá dài tự dùng cách này."
        )
        form.addRow("Hỏi đáp", self.qa_full)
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

        root.addSpacing(16)
        root.addWidget(SubtitleLabel("Bảo vệ dữ liệu trên máy này", self))
        self.protect_note = CaptionLabel(
            "Thư mục dữ liệu chứa bản sao hợp đồng và kết quả rà soát. Mã hóa bằng EFS của "
            "Windows: chỉ tài khoản Windows của bạn đọc được, kể cả khi ổ đĩa bị tháo sang máy "
            "khác. Nên sao lưu chứng chỉ EFS (lệnh cipher /x) phòng khi cài lại máy.",
            self,
        )
        self.protect_note.setWordWrap(True)
        root.addWidget(self.protect_note)
        protect_row = QHBoxLayout()
        self.encrypt_btn = PushButton(FluentIcon.CERTIFICATE, "Mã hóa thư mục dữ liệu", self)
        protect_row.addWidget(self.encrypt_btn)
        protect_row.addStretch(1)
        root.addLayout(protect_row)
        self.protect_state = BodyLabel("", self)
        self.protect_state.setWordWrap(True)
        root.addWidget(self.protect_state)
        root.addStretch(1)

        self.backend.currentIndexChanged.connect(lambda _i: self._update_rows())
        self.ca_btn.clicked.connect(self._choose_ca)
        self.cert_btn.clicked.connect(self._choose_client_cert)
        self.save_btn.clicked.connect(self.save)
        self.test_btn.clicked.connect(self.test_connection)
        self.encrypt_btn.clicked.connect(self.request_encryption)
        self.load()
        self.refresh_protection()

    def _update_rows(self) -> None:
        """Chỉ hiện các ô có tác dụng với chế độ đang chọn."""
        host = self.backend.currentData() == "HOST"
        for w in (self.url, self.client_id, self.token, self.ca_box, self.cert_box, self.qa_full):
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
        self.client_cert.setText(s.client_cert)
        self.client_key.setText(s.client_key)
        self.concurrency.setValue(s.concurrency)
        self.qa_full.setChecked(s.qa_full_context)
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
            client_cert=self.client_cert.text().strip(),
            client_key=self.client_key.text().strip(),
            concurrency=self.concurrency.value(),
            qa_full_context=self.qa_full.isChecked(),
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

    def _choose_client_cert(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Chứng chỉ máy khách", "", "Chứng chỉ (*.crt *.pem)"
        )
        if not path:
            return
        self.client_cert.setText(path)
        key = Path(path).with_suffix(".key")
        if key.exists() and not self.client_key.text().strip():
            self.client_key.setText(str(key).replace("\\", "/"))

    def refresh_protection(self) -> None:
        root = self.ctx.storage.data_dir
        last = self.ctx.protection
        if protect.pending(root):
            text, color = "Sẽ mã hóa khi mở lại ứng dụng.", "#A15C00"
        else:
            rep = protect.status(root)
            text, color = {
                "ENCRYPTED": ("✓ Thư mục dữ liệu đã được mã hóa (EFS).", "#1B7F4B"),
                "PARTIAL": (
                    f"Mới mã hóa một phần, còn {len(rep.plain or [])} mục chưa mã hóa.",
                    "#A15C00",
                ),
                "PLAIN": ("Chưa mã hóa. Bật mã hóa hoặc bật BitLocker cho ổ đĩa.", "#C62828"),
                "UNSUPPORTED": (
                    "Máy này không hỗ trợ EFS: bật BitLocker / Device Encryption cho ổ đĩa.",
                    "#C62828",
                ),
            }[rep.status]
            if last is not None and last.status == "UNSUPPORTED":
                text = "Máy này không hỗ trợ EFS: bật BitLocker / Device Encryption cho ổ đĩa."
                color = "#C62828"
        self.protect_state.setText(text)
        self.protect_state.setStyleSheet(f"color: {color};")
        self.encrypt_btn.setEnabled(not text.startswith("✓") and not protect.pending(root))

    def request_encryption(self) -> None:
        protect.request_encryption(self.ctx.storage.data_dir)
        self.refresh_protection()
        self._notify(
            "info",
            "Đã hẹn mã hóa",
            "Đóng và mở lại ứng dụng để mã hóa (tệp CSDL đang mở thì không mã hóa được).",
        )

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
                health = await host.health()
                return health, getattr(host, "token_expires_on", None)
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
    def _on_health(self, result) -> None:
        self._worker = None
        self.test_btn.setEnabled(True)
        h, expires = result if isinstance(result, tuple) else (result, None)
        msg = (
            f"API v{h.api_version} · mô hình {h.model or '?'} · embedding {h.embed_model or '?'} · "
            f"GPU {'ổn' if h.gpu_ok else 'lỗi'} · hàng đợi {h.queue_size}"
        )
        expiry, warn = token_expiry_text(expires)
        if expiry:
            msg += f" · {expiry}"
        ok = h.gpu_ok and not warn
        self._show_health(f"✓ Kết nối được: {msg}", "#1B7F4B" if ok else "#A15C00")
        self.health_checked.emit(True, msg)

    @Slot(str)
    def _on_health_failed(self, message: str) -> None:
        self._worker = None
        self.test_btn.setEnabled(True)
        self._show_health(f"✕ {message}", "#C62828")
        self.health_checked.emit(False, message)
