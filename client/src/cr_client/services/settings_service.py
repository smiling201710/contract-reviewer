"""Cài đặt kết nối máy chủ suy luận. Token KHÔNG nằm trong SQLite mà trong kho bí mật của hệ
điều hành (Windows Credential Manager qua keyring)."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from typing import Literal, Protocol

from ..ai_agent.fake_host import FakeHostClient
from ..ai_agent.host_client import HostClient, HttpHostClient, check_url
from ..storage.repositories import SettingsRepo

Backend = Literal["FAKE", "HOST"]
KEYRING_SERVICE = "ContractReviewer"


class SecretStore(Protocol):
    def get(self, name: str) -> str | None: ...
    def set(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


class KeyringSecretStore:
    def __init__(self, service: str = KEYRING_SERVICE):
        self.service = service

    def get(self, name: str) -> str | None:
        import keyring

        return keyring.get_password(self.service, name)

    def set(self, name: str, value: str) -> None:
        import keyring

        keyring.set_password(self.service, name, value)

    def delete(self, name: str) -> None:
        import keyring
        from keyring.errors import PasswordDeleteError

        with contextlib.suppress(PasswordDeleteError):
            keyring.delete_password(self.service, name)


class MemorySecretStore:
    """Dùng trong kiểm thử."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)


@dataclass
class ConnectionSettings:
    backend: Backend = "FAKE"
    host_url: str = "https://127.0.0.1:8443"
    client_id: str = "desktop-01"
    ca_cert: str = ""
    client_cert: str = ""  # mTLS: chứng chỉ máy khách (PEM), chỉ cần khi máy chủ bật
    client_key: str = ""
    concurrency: int = 2
    qa_full_context: bool = True  # hỏi đáp đọc sẵn cả hợp đồng; tắt: tra từng điều khoản như trước
    fake_latency: float = 0.6  # giây/điều khoản ở chế độ giả lập (để thấy tiến độ và nút Hủy)


class SettingsService:
    def __init__(self, repo: SettingsRepo, secrets: SecretStore):
        self.repo = repo
        self.secrets = secrets

    def load(self) -> ConnectionSettings:
        d = ConnectionSettings()
        return ConnectionSettings(
            backend=self.repo.get("backend", d.backend),  # type: ignore[arg-type]
            host_url=self.repo.get("host_url", d.host_url) or d.host_url,
            client_id=self.repo.get("client_id", d.client_id) or d.client_id,
            ca_cert=self.repo.get("ca_cert", d.ca_cert) or "",
            client_cert=self.repo.get("client_cert", d.client_cert) or "",
            client_key=self.repo.get("client_key", d.client_key) or "",
            concurrency=int(self.repo.get("concurrency", str(d.concurrency))),
            qa_full_context=self.repo.get("qa_full_context", "True") != "False",
            fake_latency=float(self.repo.get("fake_latency", str(d.fake_latency))),
        )

    def save(self, s: ConnectionSettings, token: str | None = None) -> None:
        if s.backend not in ("FAKE", "HOST"):
            raise ValueError("Chế độ không hợp lệ")
        if s.backend == "HOST":
            check_url(s.host_url)
        if not 1 <= s.concurrency <= 8:
            raise ValueError("Số yêu cầu song song phải từ 1 đến 8")
        if bool(s.client_cert) != bool(s.client_key):
            raise ValueError(
                "Chứng chỉ máy khách và khóa phải chọn cùng nhau, hoặc để trống cả hai."
            )
        keys = ("backend", "host_url", "client_id", "ca_cert", "client_cert", "client_key")
        for key in (*keys, "concurrency", "qa_full_context", "fake_latency"):
            self.repo.set(key, str(getattr(s, key)))
        if token is not None:
            if token:
                self.secrets.set(self._token_name(s.client_id), token)
            else:
                self.secrets.delete(self._token_name(s.client_id))

    @staticmethod
    def _token_name(client_id: str) -> str:
        return f"host-token:{client_id}"

    def has_token(self, client_id: str | None = None) -> bool:
        return bool(self.secrets.get(self._token_name(client_id or self.load().client_id)))

    def make_host(self, s: ConnectionSettings | None = None) -> HostClient:
        s = s or self.load()
        if s.backend == "FAKE":
            return FakeHostClient(latency=s.fake_latency)
        token = self.secrets.get(self._token_name(s.client_id))
        if not token:
            raise ValueError("Chưa nhập token truy cập máy chủ (Cài đặt → Kết nối).")
        return HttpHostClient(
            s.host_url,
            token,
            client_id=s.client_id,
            ca_cert=s.ca_cert or None,
            client_cert=s.client_cert or None,
            client_key=s.client_key or None,
        )
