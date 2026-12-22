"""Quản lý token truy cập gateway.

    python -m cr_host.tokens add desktop-ketoan   # in token MỘT lần, chỉ lưu SHA-256
    python -m cr_host.tokens list
    python -m cr_host.tokens revoke desktop-ketoan

Tệp mặc định lấy từ CR_TOKENS_FILE (hoặc --file). Token đưa cho người dùng nhập ở màn hình Cài
đặt; ứng dụng lưu nó trong Windows Credential Manager.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

from .auth import TokenStore, hash_token, new_token

CLIENT_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--file", default=os.environ.get("CR_TOKENS_FILE", "tokens.txt"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add")
    add.add_argument("client_id")
    rev = sub.add_parser("revoke")
    rev.add_argument("client_id")
    sub.add_parser("list")
    args = ap.parse_args(argv)
    path = Path(args.file)

    if args.cmd == "list":
        for c in TokenStore(path).clients():
            print(c)
        return 0
    if not CLIENT_RE.match(args.client_id):
        print("client_id chỉ gồm chữ, số, . _ - (tối đa 64 ký tự)", file=sys.stderr)
        return 2
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    kept = [ln for ln in lines if not ln.startswith(f"{args.client_id}:")]
    if args.cmd == "revoke":
        if len(kept) == len(lines):
            print(f"Không có client {args.client_id}", file=sys.stderr)
            return 1
        path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        print(f"Đã thu hồi token của {args.client_id}")
        return 0
    token = new_token()
    kept.append(f"{args.client_id}:{hash_token(token)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    print(f"Token cho {args.client_id} (chỉ hiện một lần, không lưu ở máy chủ):\n{token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
