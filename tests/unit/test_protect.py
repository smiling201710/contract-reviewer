"""Mã hóa thư mục dữ liệu bằng EFS (cr_client.storage.protect).

API EncryptFileW được thay bằng hàm giả để chạy ở mọi máy. Bản gọi EFS thật chỉ chạy khi đặt
``CR_TEST_EFS=1`` (lần đầu dùng EFS, Windows tạo chứng chỉ EFS cho tài khoản đang đăng nhập).
"""

import ctypes
import os
import sys
from pathlib import Path

import pytest
from cr_client.context import AppContext
from cr_client.services.settings_service import MemorySecretStore
from cr_client.storage import protect


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "data"
    (root / "documents").mkdir(parents=True)
    (root / "app.db").write_bytes(b"x")
    (root / "documents" / "hd.docx").write_bytes(b"y")
    return root


class FakeEfs:
    def __init__(self, fail_with: int = 0, fail_names=()):
        self.done: set[str] = set()
        self.calls: list[str] = []
        self.fail_with = fail_with
        self.fail_names = set(fail_names)

    def __call__(self, path: str) -> int:
        self.calls.append(path)
        if self.fail_with and (not self.fail_names or Path(path).name in self.fail_names):
            ctypes.set_last_error(self.fail_with)
            return 0
        self.done.add(path)
        return 1


@pytest.fixture
def fake(monkeypatch):
    efs = FakeEfs()
    monkeypatch.setattr(protect, "is_encrypted", lambda p: str(p) in efs.done)
    monkeypatch.setattr(protect.sys, "platform", "win32")
    return efs


def test_encrypts_dirs_first_then_files(tree, fake):
    rep = protect.encrypt_tree(tree, api=fake)
    assert rep.status == "ENCRYPTED" and rep.encrypted == 4
    names = [Path(c).name for c in fake.calls]
    assert names[:2] == ["data", "documents"]  # thư mục trước để tệp mới kế thừa mã hóa
    assert protect.status(tree).status == "ENCRYPTED"
    fake.calls.clear()
    assert protect.encrypt_tree(tree, api=fake).status == "ENCRYPTED"
    assert fake.calls == []  # đã mã hóa thì không gọi lại


def test_unsupported_edition(tree, fake):
    fake.fail_with = 50  # ERROR_NOT_SUPPORTED: Windows Home
    rep = protect.encrypt_tree(tree, api=fake)
    assert rep.status == "UNSUPPORTED" and "50" in rep.detail


def test_partial_keeps_request_for_next_start(tree, fake):
    fake.fail_with, fake.fail_names = 32, {"app.db"}  # ERROR_SHARING_VIOLATION: tệp đang mở
    protect.request_encryption(tree)
    rep = protect.apply_pending(tree, api=fake)
    assert rep.status == "PARTIAL" and rep.plain == ["app.db"]
    assert protect.pending(tree)  # còn hẹn: lần sau thử tiếp
    fake.fail_with = 0
    assert protect.apply_pending(tree, api=fake).status == "ENCRYPTED"
    assert not protect.pending(tree)
    assert protect.apply_pending(tree, api=fake) is None  # không hẹn thì không làm gì


def test_marker_itself_is_not_reported(tree, fake):
    protect.request_encryption(tree)
    rep = protect.status(tree)
    assert protect.MARKER not in (rep.plain or [])


def test_context_encrypts_before_opening_database(tmp_path, monkeypatch):
    seen = {}

    def fake_apply(root):
        seen["db_existed"] = (Path(root) / "app.db").exists()
        return protect.ProtectionReport("ENCRYPTED", encrypted=1)

    monkeypatch.setattr(protect, "apply_pending", fake_apply)
    ctx = AppContext.open(tmp_path / "d", secrets=MemorySecretStore())
    try:
        assert seen == {"db_existed": False}
        assert ctx.protection.status == "ENCRYPTED"
    finally:
        ctx.close()


@pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("CR_TEST_EFS") != "1",
    reason="EFS thật: đặt CR_TEST_EFS=1 trên Windows Pro",
)
def test_real_efs(tmp_path):
    root = tmp_path / "efs"
    root.mkdir()
    (root / "a.db").write_bytes(b"bi mat")
    protect.request_encryption(root)
    rep = protect.apply_pending(root)
    assert rep.status == "ENCRYPTED", rep
    new = root / "moi.docx"  # tệp tạo sau tự được mã hóa
    new.write_bytes(b"hop dong")
    assert protect.is_encrypted(new)
    assert new.read_bytes() == b"hop dong"  # chính chủ vẫn đọc bình thường
