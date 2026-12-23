"""Luồng duyệt rủi ro: thẻ, bàn phím, dải cảnh báo, hỏi trước khi phân tích lại, dừng hỏi đáp."""

import pytest
from cr_client.ai_agent.qa_agent import QAAnswer
from cr_client.services import ConnectionSettings
from cr_client.ui.main_window import MainWindow
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from qfluentwidgets import InfoBar

from tests.conftest import answer_party_a, contract


@pytest.fixture
def view(qtbot, ctx):
    ctx.settings.save(ConnectionSettings(fake_latency=0.02))
    w = MainWindow(ctx)
    qtbot.addWidget(w)
    w.resize(1366, 768)
    w.show()
    qtbot.waitExposed(w)
    w.review.question_handler = answer_party_a
    assert w.review.open_document(contract("hd_dich_vu"))
    yield w.review
    w.review.wait_for_thread()


def analyze(view, qtbot):
    with qtbot.waitSignal(view.analysis_stopped, timeout=20000) as blocker:
        view.start_analysis()
    return blocker.args[0]


def test_card_shows_clause_and_copies_suggestion(view, qtbot):
    analyze(view, qtbot)
    card = next(c for c in view.risk_panel.cards() if c.finding.category == "PENALTY")
    assert card.clause_label.text() == "Điều 5. Phạt vi phạm"
    card.copy_btn.click()
    assert QApplication.clipboard().text() == card.finding.suggested_text
    assert card.copy_btn.text() == "Đã chép"
    card.set_action("EDITED", "Nội dung của tôi")
    card.copy_btn.click()
    assert QApplication.clipboard().text() == "Nội dung của tôi"


def test_next_pending_walks_through_all_risks(view, qtbot):
    analyze(view, qtbot)
    panel = view.risk_panel
    seen = []
    while (card := panel.select_next_pending()) is not None:
        assert view.document_view.selected_finding().finding_id == card.finding.finding_id
        seen.append(card.finding.finding_id)
        qtbot.keyClick(card, Qt.Key.Key_C if len(seen) % 2 else Qt.Key.Key_B)
    assert seen == [c.finding.finding_id for c in panel.cards()] and len(seen) == 7
    actions = {c.finding.user_action for c in panel.cards()}
    assert actions == {"ACCEPTED", "IGNORED"}
    assert not panel.next_btn.isEnabled() and "7/7" in panel.review_state.text()


def test_pending_filter_hides_reviewed_cards(view, qtbot):
    analyze(view, qtbot)
    panel = view.risk_panel
    panel.cards()[0].set_action("ACCEPTED")
    panel.set_filter("PENDING")
    assert [c.isHidden() for c in panel.cards()] == [True] + [False] * 6


def test_merged_duplicate_updates_the_card_in_place(view, qtbot):
    analyze(view, qtbot)
    panel = view.risk_panel
    low = panel.cards()[-1]
    low.set_action("ACCEPTED")
    updated = low.finding.model_copy(
        update={"risk_level": "HIGH", "legal_basis": "Điều 1 X", "user_action": "PENDING"}
    )
    view._on_findings([updated])
    assert len(panel.cards()) == 7 and panel.cards()[2] is low
    assert low.finding.user_action == "ACCEPTED" and "Điều 1 X" in low.legal_label.text()
    stored = view.service.open_session(view.session_id)[1].findings
    same = next(f for f in stored if f.finding_id == updated.finding_id)
    assert (same.risk_level, same.user_action) == ("HIGH", "ACCEPTED")


def test_reanalysis_asks_before_dropping_reviewed_list(view, qtbot):
    analyze(view, qtbot)
    asked = []
    view.confirm_restart = lambda n: asked.append(n) or False
    first = view.session_id
    view.risk_panel.cards()[0].set_action("ACCEPTED")
    view.start_analysis()
    assert asked == [1] and view.session_id == first and not view.running
    view.confirm_restart = lambda n: True
    assert analyze(view, qtbot) == "finished" and view.session_id != first


def test_offline_result_is_marked_incomplete_even_after_reopening(view, qtbot, ctx, monkeypatch):
    from cr_client.ai_agent.fake_host import FakeHostClient

    monkeypatch.setattr(ctx.settings, "make_host", lambda *_a: FakeHostClient(fail_health=True))
    analyze(view, qtbot)
    assert view.banner.isVisible() and "chưa đầy đủ" in view.banner_label.text()
    assert view.banner_settings_btn.isVisible() and "chưa có AI" in view.status.text()
    sid = view.session_id
    view.open_document(contract("hd_mua_ban"))
    assert not view.banner.isVisible()
    view.open_session(sid)
    assert view.banner.isVisible() and "chưa đầy đủ" in view.banner_label.text()


def test_notifications_do_not_cover_the_toolbar(view, qtbot, tmp_path):
    analyze(view, qtbot)
    view.export_to(tmp_path / "ra_soat.docx")
    qtbot.wait(400)
    bars = [b for b in view.findChildren(InfoBar) if b.isVisible()]
    assert bars
    for bar in bars:
        assert bar.y() > view.splitter.y() and bar.geometry().right() < view.width()


def test_question_can_be_stopped(view, qtbot, ctx):
    analyze(view, qtbot)
    ctx.settings.save(ConnectionSettings(fake_latency=8.0))
    assert view.ask_agent("Thời hạn thanh toán là bao lâu?")
    chat = view.chat_panel
    view.show_side("chat")
    assert chat.cancel_btn.isVisible() and not chat.send_btn.isVisible()
    chat.cancel_btn.click()
    qtbot.waitUntil(lambda: not view.chatting, timeout=5000)
    assert chat.send_btn.isEnabled() and "dừng" in chat.view.toPlainText()


def test_answer_names_clauses_and_tells_what_was_not_read(view, qtbot):
    chat = view.chat_panel
    chat.add_answer(QAAnswer(text="Xem [c03].", partial=["Điều 5: đọc phần 1 trên tổng số 3 phần"]))
    text = chat.view.toPlainText()
    assert "[Điều 3. Thanh toán]" in text and "c03" not in text
    assert "chưa đọc hết" in text and "phần 1 trên tổng số 3" in text
