"""Điểm vào ứng dụng: ``uv run contract-reviewer [tệp.docx]``.

Biến môi trường ``CR_DATA_DIR`` đổi thư mục dữ liệu (mặc định %LOCALAPPDATA%\\ContractReviewer).
``CR_SMOKE_TEST=1``: mở CSDL (chạy migration), mở tệp .docx nếu có rồi thoát ngay; mã thoát 0 khi
mọi bước thành công — dùng để kiểm bản đóng gói PyInstaller (không có cửa sổ console).
"""

from __future__ import annotations

import os
import sys

from .context import AppContext


def main(argv: list[str] | None = None, context: AppContext | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    from PySide6.QtWidgets import QApplication

    from .ui.fluent import Theme, setTheme
    from .ui.main_window import MainWindow

    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName("Contract Reviewer")
    setTheme(Theme.LIGHT)
    ctx = context or AppContext.open(os.environ.get("CR_DATA_DIR") or None)
    window = MainWindow(ctx)
    window.show()
    opened = window.review.open_document(argv[1]) if len(argv) > 1 else True
    if os.environ.get("CR_SMOKE_TEST"):
        app.processEvents()
        if context is None:
            ctx.close()
        return 0 if opened else 3
    try:
        return app.exec()
    finally:
        if context is None:
            ctx.close()


if __name__ == "__main__":
    raise SystemExit(main())
