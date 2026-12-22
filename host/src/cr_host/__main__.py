"""Chạy gateway: ``python -m cr_host`` (cấu hình bằng biến môi trường CR_*, xem config.py).

TLS: đặt CR_TLS_CERT và CR_TLS_KEY (chứng chỉ máy chủ do CA nội bộ ký, xem
host/scripts/make_certs.sh). Không có chứng chỉ thì chỉ cho nghe trên 127.0.0.1.
"""

from __future__ import annotations

import logging
import os
import sys

import uvicorn

from .app import create_app
from .config import Settings


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    host = os.environ.get("CR_BIND", "127.0.0.1")
    port = int(os.environ.get("CR_PORT", "8443"))
    cert, key = os.environ.get("CR_TLS_CERT"), os.environ.get("CR_TLS_KEY")
    if not (cert and key) and host not in ("127.0.0.1", "localhost", "::1"):
        print("Nghe ngoài localhost bắt buộc TLS: đặt CR_TLS_CERT và CR_TLS_KEY.", file=sys.stderr)
        return 2
    settings = Settings.from_env()
    uvicorn.run(
        create_app(settings),
        host=host,
        port=port,
        ssl_certfile=cert or None,
        ssl_keyfile=key or None,
        access_log=False,  # log truy cập riêng của gateway chỉ có siêu dữ liệu
        server_header=False,
        proxy_headers=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
