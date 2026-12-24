"""Màn hình Lịch sử (F14), Cài đặt, Playbook (F15)."""

import json

import pytest
from cr_client.services import ConnectionSettings
from cr_client.ui.main_window import MainWindow
from PySide6.QtCore import Qt

from tests.conftest import answer_party_a, contract
from tools.fake_host_server import FakeHostServer


@pytest.fixture
def window(qtbot, ctx):
    ctx.settings.save(ConnectionSettings(fake_latency=0.0))
    w = MainWindow(ctx)
    w.review.question_handler = answer_party_a
    qtbot.addWidget(w)
    w.show()
    yield w
    w.review.wait_for_thread()


def run_once(window, qtbot, name="hd_mua_ban"):
    window.review.open_document(contract(name))
    with qtbot.waitSignal(window.review.analysis_stopped, timeout=10_000):
        window.review.analyze_btn.click()


def test_history_lists_and_reopens_session(window, qtbot, ctx):
    run_once(window, qtbot)
    window.review.risk_panel.cards()[0].accept_btn.click()
    window.review.open_document(contract("hd_dich_vu"))  # chuyển sang tài liệu khác
    h = window.history
    h.refresh()
    assert h.table.rowCount() == 1
    assert h.table.item(0, 2).text() == "hd_mua_ban.docx"
    assert (
        h.table.item(0, 3).text() == "Mua bán hàng hóa" and h.table.item(0, 4).text() == "Hoàn tất"
    )
    h.table.selectRow(0)
    with qtbot.waitSignal(h.open_requested) as blocker:
        h.open_btn.click()
    assert window.stackedWidget.currentWidget() is window.review
    r = window.review
    assert r.session_id == blocker.args[0] and r.title.text() == "hd_mua_ban.docx"
    assert r.risk_panel.findings()[0].user_action == "ACCEPTED"
    assert [m.category for m in r.risk_panel.missing()] == ["WARRANTY"]
    assert len(r.document_view.extraSelections()) == len(r.risk_panel.findings())
    assert r.type_box.currentData() == "SALE"
    h.table.selectRow(0)
    h.confirm_delete = lambda _name: False
    h.delete_btn.click()
    assert h.table.rowCount() == 1  # chưa xác nhận thì không xóa
    h.confirm_delete = lambda _name: True
    h.delete_btn.click()
    assert h.table.rowCount() == 0


def test_settings_save_and_health_check_over_http(window, qtbot, ctx):
    server = FakeHostServer(port=0, token="dev-token")
    server.start()
    try:
        s = window.settings
        s.backend.setCurrentIndex(1)  # HOST
        s.url.setText(server.url)
        s.client_id.setText("pc-ui")
        s.token.setText("dev-token")
        s.concurrency.setValue(3)
        assert s.save()
        conf = ctx.settings.load()
        assert (conf.backend, conf.host_url, conf.concurrency) == ("HOST", server.url, 3)
        assert ctx.settings.has_token("pc-ui") and s.token.text() == ""
        assert "Máy chủ: http://127.0.0.1" in window.review.backend_label.text()
        with qtbot.waitSignal(s.health_checked, timeout=5000) as blocker:
            s.test_btn.click()
        assert blocker.args[0] is True and "fake-rules-v1" in blocker.args[1]

        run_once(window, qtbot, "hd_dich_vu")  # phân tích thật qua HTTP
        assert any(f.source == "LLM" for f in window.review.risk_panel.findings())
        assert ctx.storage.sessions.list()[0].backend == "HOST"

        s.url.setText("http://10.1.2.3:80")
        assert not s.save()  # HTTP ngoài localhost bị từ chối
    finally:
        server.shutdown()
        server.server_close()


def test_settings_health_check_failure(window, qtbot):
    s = window.settings
    s.backend.setCurrentIndex(1)
    s.url.setText("http://127.0.0.1:9")
    s.token.setText("x")
    assert s.save()
    with qtbot.waitSignal(s.health_checked, timeout=15_000) as blocker:
        s.test_btn.click()
    assert blocker.args[0] is False


def test_playbook_view_toggle_edit_import_export(window, qtbot, ctx, tmp_path):
    p = window.playbook
    assert p.selector.count() == 5 and p.table.rowCount() == 12
    item = p.table.item(3, 0)  # PENALTY
    item.setCheckState(Qt.CheckState.Unchecked)
    assert not ctx.playbooks.list()[0].rules[3].enabled
    assert p.version_label.text() == "phiên bản 2"

    # quy tắc bị tắt thì không còn phát hiện
    run_once(window, qtbot, "hd_mua_ban")
    assert "PENALTY" not in {
        f.category for f in window.review.risk_panel.findings() if f.source == "RULE"
    }

    rule = ctx.playbooks.list()[2].rules[0]  # PAYMENT của mua bán, max 45
    p.save_rule(rule.model_copy(update={"params": {**rule.params, "max": 120}}))
    run_once(window, qtbot, "hd_mua_ban")
    assert "PAYMENT" not in {
        f.category for f in window.review.risk_panel.findings() if f.source == "RULE"
    }

    out = tmp_path / "pb.json"
    ctx.playbooks.export_json(out)
    assert (
        json.loads(out.read_text(encoding="utf-8"))["playbooks"][2]["rules"][0]["params"]["max"]
        == 120
    )
    p.reset_defaults()
    assert (
        ctx.playbooks.list()[0].rules[3].enabled
        and p.table.item(3, 0).checkState() == Qt.CheckState.Checked
    )
    assert p.import_from(str(out))
    assert ctx.playbooks.list()[2].rules[0].params["max"] == 120
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert not p.import_from(str(bad))


def test_settings_shows_token_expiry_warning(window, qtbot):
    from datetime import date, timedelta

    soon = (date.today() + timedelta(days=5)).isoformat()
    server = FakeHostServer(port=0, token="dev-token", token_expires=soon)
    server.start()
    try:
        s = window.settings
        s.backend.setCurrentIndex(1)
        s.url.setText(server.url)
        s.token.setText("dev-token")
        assert s.save()
        with qtbot.waitSignal(s.health_checked, timeout=5000) as blocker:
            s.test_btn.click()
        assert blocker.args[0] is True
        assert "còn 5 ngày" in s.health_state.text() and "token mới" in s.health_state.text()
        assert "A15C00" in s.health_state.styleSheet()  # màu cảnh báo, không phải màu "ổn"
    finally:
        server.shutdown()
        server.server_close()


def test_token_expiry_text():
    from datetime import date

    from cr_client.ui.settings_view import token_expiry_text

    today = date(2027, 1, 1)
    assert token_expiry_text(None, today) == ("", False)
    assert token_expiry_text(date.max, today) == ("token không hết hạn", False)
    assert token_expiry_text(date(2027, 6, 1), today) == ("token còn hạn tới 01/06/2027", False)
    text, warn = token_expiry_text(date(2026, 12, 30), today)
    assert warn and "còn 0 ngày" in text


def test_settings_client_cert_and_encryption(window, qtbot, ctx, tmp_path):
    from cr_client.storage import protect

    s = window.settings
    s.backend.setCurrentIndex(1)
    s.url.setText("https://127.0.0.1:8443")
    s.client_cert.setText(str(tmp_path / "pc.crt"))
    assert not s.save()  # chứng chỉ máy khách phải đi kèm khóa
    s.client_key.setText(str(tmp_path / "pc.key"))
    assert s.save()
    conf = ctx.settings.load()
    assert conf.client_cert.endswith("pc.crt") and conf.client_key.endswith("pc.key")

    assert s.encrypt_btn.isEnabled()
    s.encrypt_btn.click()
    assert protect.pending(ctx.storage.data_dir)  # hẹn mã hóa ở lần mở sau
    assert "mở lại" in s.protect_state.text() and not s.encrypt_btn.isEnabled()
