"""Quản lý token truy cập gateway.

    python -m cr_host.tokens add desktop-ketoan            # hạn 180 ngày; in token MỘT lần
    python -m cr_host.tokens add may-danh-gia --days 7
    python -m cr_host.tokens add desktop-ketoan --days 0   # không hết hạn (không khuyến khích)
    python -m cr_host.tokens rotate desktop-ketoan         # token mới; token cũ còn dùng 7 ngày
    python -m cr_host.tokens list                          # client, hạn, trạng thái
    python -m cr_host.tokens revoke desktop-ketoan         # mọi token của client mất hiệu lực ngay
    python -m cr_host.tokens prune                         # xóa dòng đã hết hạn

Tệp mặc định lấy từ CR_TOKENS_FILE (hoặc --file). Máy chủ chỉ lưu SHA-256 của token. Token đưa
cho người dùng nhập ở màn hình Cài đặt; ứng dụng lưu nó trong Windows Credential Manager.
Tệp được ghi tại chỗ (không đổi tên tệp tạm) vì docker compose gắn riêng tệp này vào container.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

from .auth import TokenEntry, hash_token, new_token, parse_line, utc_today

CLIENT_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
DEFAULT_DAYS = 180
DEFAULT_GRACE_DAYS = 7
WARN_DAYS = 14


def _read(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _write(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _of(line: str, client: str) -> TokenEntry | None:
    entry = parse_line(line)
    return entry if entry is not None and entry.client == client else None


def _expiry(days: int, today: date) -> date | None:
    return today + timedelta(days=days) if days > 0 else None


def _status(entry: TokenEntry, today: date) -> str:
    if entry.expires_on is None:
        return "không hết hạn"
    left = (entry.expires_on - today).days
    if left < 0:
        return f"ĐÃ HẾT HẠN ({entry.expires_on.isoformat()})"
    warn = " — sắp hết hạn, dùng rotate" if left <= WARN_DAYS else ""
    return f"hạn {entry.expires_on.isoformat()} (còn {left} ngày){warn}"


def main(argv: list[str] | None = None, today: date | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    today = today or utc_today()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--file", default=os.environ.get("CR_TOKENS_FILE", "tokens.txt"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add", help="tạo token (thay mọi token cũ của client)")
    add.add_argument("client_id")
    add.add_argument("--days", type=int, default=DEFAULT_DAYS, help="số ngày hiệu lực, 0 = mãi")
    rot = sub.add_parser("rotate", help="tạo token mới, token cũ còn dùng thêm --grace-days")
    rot.add_argument("client_id")
    rot.add_argument("--days", type=int, default=DEFAULT_DAYS)
    rot.add_argument("--grace-days", type=int, default=DEFAULT_GRACE_DAYS)
    rev = sub.add_parser("revoke")
    rev.add_argument("client_id")
    sub.add_parser("list")
    sub.add_parser("prune")
    args = ap.parse_args(argv)
    path = Path(args.file)
    lines = _read(path)

    if args.cmd == "list":
        for line in lines:
            entry = parse_line(line)
            if entry is not None:
                print(f"{entry.client:<24} {_status(entry, today)}")
        return 0
    if args.cmd == "prune":
        kept = [ln for ln in lines if (e := parse_line(ln)) is None or not e.expired(today)]
        _write(path, kept)
        print(f"Đã xóa {len(lines) - len(kept)} token hết hạn")
        return 0

    client = args.client_id
    if not CLIENT_RE.match(client):
        print("client_id chỉ gồm chữ, số, . _ - (tối đa 64 ký tự)", file=sys.stderr)
        return 2
    others = [ln for ln in lines if _of(ln, client) is None]
    if args.cmd == "revoke":
        if len(others) == len(lines):
            print(f"Không có client {client}", file=sys.stderr)
            return 1
        _write(path, others)
        print(f"Đã thu hồi mọi token của {client}")
        return 0

    if args.days < 0 or getattr(args, "grace_days", 0) < 0:
        print("Số ngày không được âm", file=sys.stderr)
        return 2
    kept = others
    if args.cmd == "rotate":
        old = [e for ln in lines if (e := _of(ln, client)) is not None and not e.expired(today)]
        if not old:
            print(f"{client} chưa có token còn hạn, dùng add", file=sys.stderr)
            return 1
        grace_end = today + timedelta(days=args.grace_days)
        for e in old:  # token cũ chỉ còn dùng tới hết thời gian chuyển tiếp
            end = grace_end if e.expires_on is None else min(e.expires_on, grace_end)
            if args.grace_days > 0:
                kept.append(TokenEntry(e.client, e.digest, end).line())
    token = new_token()
    entry = TokenEntry(client, hash_token(token), _expiry(args.days, today))
    kept.append(entry.line())
    _write(path, kept)
    print(f"Token cho {client} ({_status(entry, today)}; chỉ hiện một lần, không lưu ở máy chủ):")
    print(token)
    if args.cmd == "rotate" and args.grace_days > 0:
        print(f"Token cũ còn dùng tới hết {grace_end.isoformat()}: nhập token mới trước ngày đó.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
