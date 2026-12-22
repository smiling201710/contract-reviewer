from cr_client import app
from cr_client.services import MemorySecretStore
from cr_client.ui.main_window import MainWindow
from PySide6.QtWidgets import QApplication

from tests.conftest import contract


def _capture(monkeypatch):
    created = []
    orig_init = MainWindow.__init__

    def init(self, *a, **k):
        orig_init(self, *a, **k)
        created.append(self)

    monkeypatch.setattr(MainWindow, "__init__", init)
    monkeypatch.setattr(QApplication, "exec", lambda self: 0)
    return created


def test_main_opens_file_from_command_line(qtbot, monkeypatch, ctx):
    created = _capture(monkeypatch)
    assert app.main(["contract-reviewer", str(contract("hd_mua_ban"))], context=ctx) == 0
    (window,) = created
    qtbot.addWidget(window)
    assert window.review.doc is not None
    assert window.review.title.text() == "hd_mua_ban.docx"
    assert "7 điều khoản" in window.review.status.text()


def test_main_uses_data_dir_from_environment(qtbot, monkeypatch, tmp_path):
    created = _capture(monkeypatch)
    monkeypatch.setenv("CR_DATA_DIR", str(tmp_path / "du_lieu"))
    monkeypatch.setattr(
        "cr_client.context.KeyringSecretStore", MemorySecretStore
    )  # không chạm kho thật
    assert app.main(["contract-reviewer"]) == 0
    (window,) = created
    qtbot.addWidget(window)
    assert (tmp_path / "du_lieu" / "app.db").exists()
    assert window.ctx.storage.data_dir == tmp_path / "du_lieu"


def test_smoke_test_mode(tmp_path, monkeypatch, qapp):
    """CR_SMOKE_TEST: mở CSDL + tài liệu rồi thoát ngay (dùng kiểm bản đóng gói)."""
    monkeypatch.setenv("CR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CR_SMOKE_TEST", "1")
    monkeypatch.setattr("cr_client.context.KeyringSecretStore", MemorySecretStore)
    assert app.main(["contract-reviewer", str(contract("hd_dich_vu"))]) == 0
    assert (tmp_path / "data" / "app.db").exists()
    assert app.main(["contract-reviewer", str(tmp_path / "khong-co.docx")]) == 3
