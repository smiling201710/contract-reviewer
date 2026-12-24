"""Gom các dịch vụ của ứng dụng; giao diện chỉ nhận một ``AppContext``."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from platformdirs import user_data_dir

from .services.playbook_service import PlaybookService
from .services.review_service import ReviewService
from .services.settings_service import KeyringSecretStore, SecretStore, SettingsService
from .storage import protect
from .storage.store import Storage, open_storage

APP_NAME = "ContractReviewer"


def default_data_dir() -> Path:
    # %LOCALAPPDATA%\ContractReviewer trên Windows: dữ liệu ở lại trên máy người dùng
    return Path(user_data_dir(APP_NAME, appauthor=False))


@dataclass
class AppContext:
    storage: Storage
    settings: SettingsService
    review: ReviewService
    playbooks: PlaybookService
    # kết quả mã hóa EFS lúc khởi động (None: không có hẹn mã hóa)
    protection: protect.ProtectionReport | None = field(default=None)

    @classmethod
    def open(
        cls, data_dir: str | Path | None = None, secrets: SecretStore | None = None
    ) -> AppContext:
        root = Path(data_dir or default_data_dir())
        report = protect.apply_pending(root)  # phải chạy trước khi mở tệp CSDL
        storage = open_storage(root)
        settings = SettingsService(storage.settings, secrets or KeyringSecretStore())
        return cls(
            storage=storage,
            settings=settings,
            review=ReviewService(storage, settings),
            playbooks=PlaybookService(storage.playbooks, storage.laws),
            protection=report,
        )

    def close(self) -> None:
        self.storage.close()
