# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec cho ứng dụng desktop (chỉ client; máy chủ suy luận chạy riêng).

Build:  uv run --group build pyinstaller packaging/contract_reviewer.spec --noconfirm
Kết quả: dist/ContractReviewer/ContractReviewer.exe (dạng thư mục: khởi động nhanh, ít bị
phần mềm diệt virus nghi ngờ hơn dạng một tệp).
"""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent  # noqa: F821 (biến do PyInstaller cung cấp)

datas = [
    # Playbook, điều luật mặc định (importlib.resources)
    *collect_data_files("cr_client", includes=["assets/*.json"]),
    # Alembic nạp migration theo đường dẫn tệp: phải mang theo cả .py và template
    *collect_data_files(
        "cr_client",
        includes=["storage/migrations/*.py", "storage/migrations/*.mako",
                  "storage/migrations/versions/*.py"],
        include_py_files=True,  # mặc định PyInstaller bỏ .py khỏi data
    ),
    *collect_data_files("qfluentwidgets"),
    *copy_metadata("keyring"),  # keyring tìm backend qua entry point
]
binaries = [(str(p), "sqlite_vec") for p in Path(__import__("sqlite_vec").__file__).parent.glob("*.dll")]
hiddenimports = [
    *collect_submodules("cr_client"),
    *collect_submodules("keyring.backends"),
    "win32ctypes.core",
    "aiosqlite",
    "langgraph.checkpoint.sqlite.aio",
    "sqlalchemy.dialects.sqlite",
    "alembic.runtime.migration",
    "alembic.ddl.sqlite",
]
excludes = [
    "cr_host", "fastapi", "uvicorn", "starlette",  # mã máy chủ không vào bản desktop
    "tkinter", "pytest", "IPython", "matplotlib", "numpy.tests",
]
# langsmith được langgraph import nên không loại được; tracing bị tắt cứng trong
# cr_client/__init__.py (có test chặn kết nối ra ngoài).

a = Analysis(  # noqa: F821
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ContractReviewer",
    # CR_BUILD_CONSOLE=1: bản có cửa sổ console để đọc traceback khi gỡ lỗi bản đóng gói
    console=bool(os.environ.get("CR_BUILD_CONSOLE")),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ContractReviewer", upx=False)  # noqa: F821
