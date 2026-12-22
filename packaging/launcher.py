"""Điểm vào của bản đóng gói PyInstaller (không dùng trực tiếp khi phát triển)."""

import sys

from cr_client.app import main

if __name__ == "__main__":
    sys.exit(main())
