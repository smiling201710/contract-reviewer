"""Mã hóa thư mục dữ liệu trên máy người dùng bằng EFS (Encrypting File System của Windows).

Thư mục dữ liệu chứa ``app.db`` (kết quả, lịch sử), ``checkpoints.db`` và ``documents/`` (bản sao
hợp đồng). Mã hóa cả thư mục, không riêng tệp SQLite, vì bản sao hợp đồng mới là phần nhạy cảm
nhất; tệp tạo sau trong thư mục đã mã hóa (tệp WAL, hợp đồng mới) tự được mã hóa.

- Khóa EFS gắn với tài khoản Windows đang đăng nhập: người dùng khác trên máy, hoặc ai tháo ổ đĩa
  sang máy khác, chỉ đọc được bản mã. Ứng dụng không giữ khóa hay mật khẩu nào.
- Tệp đang mở không mã hóa được, nên bật mã hóa = ghi một tệp đánh dấu, lần khởi động sau mã hóa
  trước khi mở CSDL.
- EFS không có trên Windows Home hay ổ không phải NTFS: khi đó báo "không hỗ trợ" và khuyên bật
  BitLocker / Device Encryption cho ổ đĩa.
- Mất tài khoản Windows (cài lại máy, quản trị đặt lại mật khẩu) là mất khóa: nên sao lưu chứng
  chỉ EFS (``cipher /x``). Hợp đồng gốc không nằm ở đây nên chỉ mất lịch sử rà soát.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

log = logging.getLogger(__name__)

MARKER = "encrypt.request"
FILE_ATTRIBUTE_ENCRYPTED = 0x4000

Status = Literal["ENCRYPTED", "PARTIAL", "PLAIN", "UNSUPPORTED"]


@dataclass
class ProtectionReport:
    status: Status
    encrypted: int = 0  # số tệp đã mã hóa
    plain: list[str] | None = None  # tệp chưa mã hóa (đường dẫn tương đối, tối đa 20)
    detail: str = ""


def is_encrypted(path: Path) -> bool:
    attrs = getattr(os.stat(path), "st_file_attributes", 0)
    return bool(attrs & FILE_ATTRIBUTE_ENCRYPTED)


def _encrypt_file_api():
    if sys.platform != "win32":
        return None
    try:
        fn = ctypes.WinDLL("advapi32", use_last_error=True).EncryptFileW
    except (OSError, AttributeError):
        return None
    fn.argtypes = [ctypes.c_wchar_p]
    fn.restype = ctypes.c_int
    return fn


def _walk(root: Path):
    yield root
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        for name in dirnames:
            yield base / name
        for name in filenames:
            if name != MARKER:
                yield base / name


def status(root: Path) -> ProtectionReport:
    """Trạng thái mã hóa của thư mục dữ liệu và mọi thứ bên trong."""
    root = Path(root)
    if sys.platform != "win32":
        return ProtectionReport("UNSUPPORTED", detail="EFS chỉ có trên Windows")
    if not root.exists():
        return ProtectionReport("PLAIN")
    enc, plain = 0, []
    for p in _walk(root):
        try:
            if is_encrypted(p):
                enc += 1
            else:
                plain.append(str(p.relative_to(root)) or ".")
        except OSError:
            continue
    if not plain:
        return ProtectionReport("ENCRYPTED", encrypted=enc)
    return ProtectionReport("PARTIAL" if enc else "PLAIN", encrypted=enc, plain=plain[:20])


def encrypt_tree(root: Path, api=None) -> ProtectionReport:
    """Mã hóa thư mục (để tệp mới tự mã hóa) rồi từng tệp bên trong. Gọi khi CSDL chưa mở."""
    root = Path(root)
    api = api if api is not None else _encrypt_file_api()
    if api is None:
        return ProtectionReport("UNSUPPORTED", detail="EFS chỉ có trên Windows")
    failed: list[str] = []
    last_error = 0
    done = 0
    # thư mục trước (để tệp tạo trong lúc làm cũng được mã hóa), rồi tới tệp
    items = sorted(_walk(root), key=lambda p: (not p.is_dir(), len(p.parts)))
    for p in items:
        try:
            if is_encrypted(p):
                done += 1
                continue
        except OSError:
            continue
        if api(str(p)):
            done += 1
        else:
            last_error = ctypes.get_last_error() if sys.platform == "win32" else 0
            failed.append(str(p.relative_to(root)) or ".")
    if not failed:
        return ProtectionReport("ENCRYPTED", encrypted=done)
    # 50 = ERROR_NOT_SUPPORTED (Windows Home), 6006/6008/6009: EFS bị tắt / không có chứng chỉ
    unsupported = last_error in (50, 6006, 6008, 6009) and done == 0
    return ProtectionReport(
        "UNSUPPORTED" if unsupported else ("PARTIAL" if done else "PLAIN"),
        encrypted=done,
        plain=failed[:20],
        detail=f"Windows báo lỗi {last_error}" if last_error else "",
    )


def request_encryption(root: Path) -> None:
    """Hẹn mã hóa ở lần khởi động sau (tệp CSDL đang mở thì không mã hóa được)."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text("1", encoding="ascii")


def pending(root: Path) -> bool:
    return (Path(root) / MARKER).exists()


def apply_pending(root: Path, api=None) -> ProtectionReport | None:
    """Khi khởi động, trước khi mở CSDL: có hẹn thì mã hóa. Lỗi không chặn ứng dụng mở."""
    root = Path(root)
    if not pending(root):
        return None
    try:
        report = encrypt_tree(root, api=api)
    except OSError as exc:
        log.warning("efs_failed error=%s", type(exc).__name__)
        report = ProtectionReport("PLAIN", detail=str(exc))
    log.info("efs status=%s encrypted=%s failed=%s", report.status, report.encrypted, report.plain)
    if report.status != "PARTIAL":  # PARTIAL: giữ hẹn, lần sau thử tiếp tệp còn lại
        (root / MARKER).unlink(missing_ok=True)
    return report
