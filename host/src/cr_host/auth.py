"""Xác thực bằng token Bearer.

Gateway chỉ lưu SHA-256 của token (tệp ``tokens.txt``, mỗi dòng ``client_id:hex``), không lưu
token gốc. Thu hồi = xóa dòng; tệp được đọc lại khi thay đổi, không cần khởi động lại.
So sánh bằng ``hmac.compare_digest`` để không lộ thông tin qua thời gian phản hồi.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from pathlib import Path


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


class TokenStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._entries: list[tuple[str, str]] = []

    def _reload(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self._entries, self._mtime = [], None
            return
        if mtime == self._mtime:
            return
        entries = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            client, digest = line.rsplit(":", 1)
            if len(digest) == 64:
                entries.append((client.strip(), digest.lower()))
        self._entries, self._mtime = entries, mtime

    def client_for(self, token: str | None) -> str | None:
        """client_id của token hợp lệ, hoặc None."""
        if not token:
            return None
        digest = hash_token(token)
        with self._lock:
            self._reload()
            entries = list(self._entries)
        found = None
        for client, expected in entries:  # duyệt hết, không dừng sớm
            if hmac.compare_digest(digest, expected):
                found = client
        return found

    def clients(self) -> list[str]:
        with self._lock:
            self._reload()
            return [c for c, _ in self._entries]
