"""Xác thực bằng token Bearer.

Gateway chỉ lưu SHA-256 của token (tệp ``tokens.txt``), không lưu token gốc. Mỗi dòng::

    client_id:sha256hex               # không hết hạn (dạng cũ)
    client_id:sha256hex:2027-06-30    # dùng được hết ngày 30/06/2027 (giờ UTC)

Một client có thể có nhiều dòng trong lúc xoay vòng token (token cũ còn hạn ngắn). Thu hồi = xóa
dòng; tệp được đọc lại khi thay đổi, không cần khởi động lại. Dòng hỏng (sai độ dài băm, sai ngày)
bị bỏ qua, tức là token đó không dùng được. So sánh bằng ``hmac.compare_digest`` để không lộ
thông tin qua thời gian phản hồi.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


def utc_today() -> date:
    return datetime.now(UTC).date()


@dataclass(frozen=True)
class TokenEntry:
    client: str
    digest: str
    expires_on: date | None = None  # None = không hết hạn

    def expired(self, today: date | None = None) -> bool:
        return self.expires_on is not None and (today or utc_today()) > self.expires_on

    def line(self) -> str:
        tail = f":{self.expires_on.isoformat()}" if self.expires_on else ""
        return f"{self.client}:{self.digest}{tail}"


def parse_line(line: str) -> TokenEntry | None:
    """Một dòng của tokens.txt, hoặc None nếu là dòng trống, chú thích hay dòng hỏng."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    parts = [p.strip() for p in line.split(":")]
    if len(parts) not in (2, 3) or not parts[0]:
        return None
    digest = parts[1].lower()
    if not _HEX64.match(digest):
        return None
    expires = None
    if len(parts) == 3:
        try:
            expires = date.fromisoformat(parts[2])
        except ValueError:
            return None  # ngày hỏng: không đoán, coi như không có token
    return TokenEntry(parts[0], digest, expires)


def read_entries(path: Path) -> list[TokenEntry]:
    if not path.exists():
        return []
    entries = (parse_line(ln) for ln in path.read_text(encoding="utf-8").splitlines())
    return [e for e in entries if e is not None]


class TokenStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._entries: list[TokenEntry] = []

    def _reload(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self._entries, self._mtime = [], None
            return
        if mtime == self._mtime:
            return
        self._entries, self._mtime = read_entries(self.path), mtime

    def lookup(self, token: str | None) -> TokenEntry | None:
        """Dòng khớp token (kể cả đã hết hạn, để báo đúng lý do), hoặc None."""
        if not token:
            return None
        digest = hash_token(token)
        with self._lock:
            self._reload()
            entries = list(self._entries)
        found = None
        for entry in entries:  # duyệt hết, không dừng sớm
            if hmac.compare_digest(digest, entry.digest):
                found = entry
        return found

    def client_for(self, token: str | None, today: date | None = None) -> str | None:
        """client_id của token hợp lệ và còn hạn, hoặc None."""
        entry = self.lookup(token)
        if entry is None or entry.expired(today):
            return None
        return entry.client

    def clients(self) -> list[str]:
        with self._lock:
            self._reload()
            return list(dict.fromkeys(e.client for e in self._entries))
