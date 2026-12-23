"""Tiêu chí mini-lab Module 2, nay chạy qua pipeline Module 4 + lưu trữ Module 5 (pytest-qt)."""

import threading
import time

import docx
import pytest
from cr_client.ai_agent.fake_host import FakeHostClient
from cr_client.services import ConnectionSettings
from cr_client.ui.main_window import MainWindow
from cr_shared.schemas import RiskFinding, Span
from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import QApplication, QSplitter

from tests.conftest import answer_party_a, contract


def set_latency(ctx, seconds: float) -> None:
    ctx.settings.save(ConnectionSettings(fake_latency=seconds))


@pytest.fixture
def window(qtbot, ctx):
    set_latency(ctx, 1.0)  # 9 điều khoản, 2 song song -> ~5 giây như tiêu chí M2
    w = MainWindow(ctx)
    w.review.question_handler = answer_party_a
    qtbot.addWidget(w)
    w.resize(1280, 800)
    w.show()
    qtbot.waitExposed(w)
    yield w
    w.review.wait_for_thread()


@pytest.fixture
def view(window):
    assert window.review.open_document(contract("hd_dich_vu"))
    return window.review


def analyze(view, qtbot, timeout=10_000):
    with qtbot.waitSignal(view.analysis_stopped, timeout=timeout) as blocker:
        view.analyze_btn.click()
    return blocker.args[0]


def test_layout_is_fluent_window_with_two_column_splitter(window):
    from qfluentwidgets import FluentWindow

    assert isinstance(window, FluentWindow)
    assert isinstance(window.review.splitter, QSplitter)
    assert window.review.splitter.count() == 2
    assert window.review.splitter.widget(0) is window.review.document_view
    side = window.review.splitter.widget(1)
    assert side is window.review.side  # cột phải: thẻ "Rủi ro" | "Hỏi đáp"
    assert window.review.side_stack.indexOf(window.review.risk_panel) == 0
    assert window.review.side_stack.indexOf(window.review.chat_panel) == 1


def test_document_shows_numbering_labels(view):
    text = view.document_view.toPlainText()
    assert "Điều 3. Thanh toán" in text
    assert "3.1. Bên A thanh toán cho Bên B trong vòng 60 ngày" in text
    assert view.analyze_btn.isEnabled() and not view.export_btn.isEnabled()


def _finding(pid, start, end, quote, level="HIGH", fid="f001"):
    return RiskFinding(
        finding_id=fid,
        clause_id="c01",
        source="LLM",
        risk_level=level,
        category="TEST",
        exact_quote=quote,
        span=Span(paragraph_id=pid, start=start, end=end),
        match_score=100,
        explanation="x",
    )


def test_highlight_matches_quote_including_nfd_and_table(view):
    by_id = view.doc.parsed.by_id()
    cases = [
        ("p0025", "không chịu trách nhiệm"),  # nguồn NFD
        ("t00r02c02p00", "trong vòng 60 ngày"),  # ô bảng (có tiền tố)
        ("p0017", "trong vòng 60 ngày"),  # đoạn có nhãn "3.1."
    ]
    findings = []
    for i, (pid, quote) in enumerate(cases):
        s = by_id[pid].text.index(quote)
        findings.append(_finding(pid, s, s + len(quote), quote, fid=f"f{i}"))
    view.document_view.set_findings(findings)
    sels = view.document_view.extraSelections()
    assert sorted(s.cursor.selectedText() for s in sels) == sorted(q for _, q in cases)
    for f in findings:
        assert view.document_view.text_at(f.span) == f.exact_quote


def test_highlight_handles_utf16_surrogates(qtbot):
    from cr_client.ui.document_view import DocumentView
    from cr_shared.schemas import Paragraph

    dv = DocumentView()
    qtbot.addWidget(dv)
    text = "Ký hiệu 𝐀𝐁 rồi đến phạt 15% giá trị"  # 𝐀, 𝐁 chiếm 2 đơn vị UTF-16 mỗi ký tự
    dv.set_paragraphs([Paragraph(paragraph_id="p0001", text=text, numbering="1.")])
    s = text.index("phạt")
    assert dv.text_at(Span(paragraph_id="p0001", start=s, end=s + 8)) == "phạt 15%"


def test_select_card_scrolls_quote_to_middle(view, qtbot):
    view.window().resize(1280, 460)  # cửa sổ thấp để ô văn bản phải cuộn
    qtbot.wait(50)
    dv = view.document_view
    para = view.doc.parsed.by_id()["p0022"]  # giữa văn bản: "phạt 15% giá trị…"
    s = para.text.index("phạt 15%")
    f = _finding("p0022", s, s + 8, "phạt 15%")
    card = view.risk_panel.add_finding(f)
    dv.add_finding(f)
    dv.verticalScrollBar().setValue(0)
    qtbot.mouseClick(card, Qt.MouseButton.LeftButton)

    bar = dv.verticalScrollBar()
    assert dv.selected_finding() is f
    assert 0 < bar.value() < bar.maximum()
    rect = dv.cursorRect()
    assert abs(rect.center().y() - dv.viewport().height() // 2) <= rect.height()
    selected = [x for x in dv.extraSelections() if x.format.fontUnderline()]
    assert [x.cursor.selectedText() for x in selected] == ["phạt 15%"]


def test_analysis_runs_on_worker_thread_and_ui_stays_responsive(view, qtbot, monkeypatch):
    main_thread = QThread.currentThread()
    seen = {"infer_threads": set(), "ui_threads": set()}
    real_infer = FakeHostClient.infer

    async def spy(self, request):
        seen["infer_threads"].add(threading.get_ident())
        return await real_infer(self, request)

    monkeypatch.setattr(FakeHostClient, "infer", spy)
    orig_add = view.risk_panel.add_finding

    def add(f):
        seen["ui_threads"].add(QThread.currentThread() is main_thread)
        return orig_add(f)

    monkeypatch.setattr(view.risk_panel, "add_finding", add)

    gaps, last = [], [time.monotonic()]  # độ trễ vòng lặp sự kiện: timer 20 ms

    def tick():
        now = time.monotonic()
        gaps.append(now - last[0])
        last[0] = now

    timer = QTimer()
    timer.timeout.connect(tick)
    timer.start(20)

    t0 = time.monotonic()
    with qtbot.waitSignal(view.analysis_stopped, timeout=15_000) as blocker:
        view.analyze_btn.click()
        assert view.running and view.cancel_btn.isEnabled() and not view.analyze_btn.isEnabled()
        qtbot.wait(1000)
        bar = view.document_view.verticalScrollBar()  # vẫn cuộn được trong lúc phân tích
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        assert bar.value() == bar.maximum()
        assert view.risk_panel.findings()  # kết quả luật cứng đã hiện trong lúc mô hình còn chạy
    elapsed = time.monotonic() - t0
    timer.stop()

    assert blocker.args == ["finished"]
    assert 4.5 <= elapsed <= 8.0
    assert max(gaps) < 0.25, f"vòng lặp sự kiện bị chặn {max(gaps):.3f}s"
    assert threading.get_ident() not in seen["infer_threads"] and seen["infer_threads"]
    assert seen["ui_threads"] == {True}
    assert len(view.risk_panel.findings()) == 7
    assert len(view.document_view.extraSelections()) == 7
    assert [m.category for m in view.risk_panel.missing()] == ["FORCE_MAJEURE", "DISPUTE"]
    assert view.type_box.currentData() == "SERVICE" and view.commercial_box.currentData() == "YES"
    assert view.export_btn.isEnabled()


def test_cancel_stops_within_one_second_and_is_saved(view, qtbot, ctx):
    view.analyze_btn.click()
    qtbot.wait(1200)
    with qtbot.waitSignal(view.analysis_stopped, timeout=2000) as blocker:
        t0 = time.monotonic()
        view.cancel_btn.click()
    assert blocker.args == ["cancelled"]
    assert time.monotonic() - t0 <= 1.0
    assert not view.running and view.analyze_btn.isEnabled()
    assert "Đã hủy" in view.status.text()
    sess = ctx.storage.sessions.get(view.session_id)
    assert sess.status == "CANCELLED" and len(sess.findings) == len(view.risk_panel.findings())


def test_actions_are_saved_immediately(view, qtbot, ctx):
    set_latency(ctx, 0.02)
    assert analyze(view, qtbot) == "finished"
    cards = view.risk_panel.cards()
    cards[0].accept_btn.click()
    view.edit_card(cards[1], "Hợp đồng chỉ gia hạn khi hai bên đồng ý bằng văn bản.")
    cards[2].ignore_btn.click()
    sess = ctx.storage.sessions.get(view.session_id)
    by_id = {f.finding_id: f for f in sess.findings}
    assert by_id[cards[0].finding.finding_id].user_action == "ACCEPTED"
    assert by_id[cards[1].finding.finding_id].final_text.startswith("Hợp đồng chỉ gia hạn")
    assert by_id[cards[2].finding.finding_id].user_action == "IGNORED"
    assert sess.status == "COMPLETED" and sess.contract_type == "SERVICE"


def test_export_from_ui_respects_ignored_cards(view, qtbot, ctx, tmp_path):
    set_latency(ctx, 0.02)
    analyze(view, qtbot)
    cards = view.risk_panel.cards()
    cards[0].ignore_btn.click()
    assert view.risk_panel.findings()[0].user_action == "IGNORED"
    assert len(view.document_view.extraSelections()) == 6  # rủi ro đã bỏ qua không còn tô
    out = tmp_path / "ra_soat.docx"
    assert view.export_to(out) == 8  # 6 rủi ro + 2 điều khoản thiếu
    comments = [c.text for c in docx.Document(str(out)).comments]
    assert len(comments) == 8
    assert sum(c.startswith("[Rủi ro ") for c in comments) == 6
    assert "[Thiếu điều khoản · Rủi ro TRUNG BÌNH] Bất khả kháng" in comments[0]


def test_filter_risk_level_and_missing(view, qtbot, ctx):
    set_latency(ctx, 0.02)
    analyze(view, qtbot)
    panel = view.risk_panel
    assert [c.finding.risk_level for c in panel.cards()] == ["HIGH", "HIGH"] + ["MEDIUM"] * 4 + [
        "LOW"
    ]
    panel.set_filter("HIGH")
    assert sum(not c.isHidden() for c in panel.cards()) == 2
    panel.set_filter("MISSING")
    assert sum(not c.isHidden() for c in panel.cards()) == 0
    panel.set_filter("all")
    assert sum(not c.isHidden() for c in panel.cards()) == 7
    assert "Thiếu 2 điều khoản" in panel.summary.text()


def test_manual_meta_is_used(view, qtbot, ctx):
    set_latency(ctx, 0.02)
    from cr_client.ui.review_view import _select

    _select(view.type_box, "SERVICE")
    _select(view.commercial_box, "NO")  # dân sự: không áp trần 8%
    analyze(view, qtbot)
    assert "PENALTY" not in {f.category for f in view.risk_panel.findings() if f.source == "RULE"}


def test_unverified_finding_shows_label_and_no_highlight(view, qtbot):
    f = RiskFinding(
        finding_id="f900",
        clause_id="c03",
        source="LLM",
        risk_level="HIGH",
        category="WAIVER",
        exact_quote="Bên A từ bỏ quyền",
        span=None,
        match_score=42,
        explanation="x",
    )
    card = view.risk_panel.add_finding(f)
    view.document_view.add_finding(f)
    assert "Chưa kiểm chứng" in card.unverified_label.text()
    assert view.document_view.extraSelections() == []
    assert view.document_view.highlight(f) is False


def test_open_invalid_file_keeps_state(window, tmp_path):
    bad = tmp_path / "x.doc"
    bad.write_bytes(b"0" * 10)
    assert not window.review.open_document(bad)
    assert window.review.doc is None and not window.review.analyze_btn.isEnabled()


def test_missing_token_blocks_host_mode(view, ctx):
    ctx.settings.save(
        ConnectionSettings(backend="HOST", host_url="http://127.0.0.1:9", client_id="x")
    )
    view.analyze_btn.click()
    assert not view.running and view.session_id is None


def test_table_is_rendered_as_grid_and_positions_hold(view):
    from PySide6.QtGui import QTextTable

    dv = view.document_view
    tables = [f for f in dv.document().rootFrame().childFrames() if isinstance(f, QTextTable)]
    assert tables
    for p in view.doc.paragraphs:  # mọi đoạn (trong và sau bảng) vẫn định vị đúng nguyên văn
        if p.text:
            span = Span(paragraph_id=p.paragraph_id, start=0, end=len(p.text))
            assert dv.text_at(span) == p.text


def test_click_highlight_selects_card(view, qtbot):
    para = view.doc.parsed.by_id()["p0022"]
    s = para.text.index("phạt 15%")
    f = _finding("p0022", s, s + 8, "phạt 15%")
    card = view.risk_panel.add_finding(f)
    view.document_view.add_finding(f)
    view.risk_panel.set_filter("LOW")  # thẻ đang bị lọc ẩn
    view.show_side("chat")
    dv = view.document_view
    start, end = dv.span_positions(f.span)
    cursor = dv.textCursor()
    cursor.setPosition((start + end) // 2)
    dv.setTextCursor(cursor)
    dv.center_on(cursor)
    qtbot.mouseClick(dv.viewport(), Qt.MouseButton.LeftButton, pos=dv.cursorRect(cursor).center())
    assert card.is_current and not card.isHidden()
    assert view.side_stack.currentWidget() is view.risk_panel
    assert dv.selected_finding().finding_id == f.finding_id


def test_undo_returns_card_to_pending(view, qtbot, ctx):
    set_latency(ctx, 0.02)
    analyze(view, qtbot)
    card = view.risk_panel.cards()[0]
    fid = card.finding.finding_id
    view.document_view.highlight(card.finding)
    card.ignore_btn.click()
    assert view.document_view.selected_finding() is None  # đã bỏ qua thì không còn tô đậm
    assert "Đã duyệt 1/7" in view.risk_panel.review_state.text()
    card.undo_btn.click()
    assert card.finding.user_action == "PENDING"
    sess = ctx.storage.sessions.get(view.session_id)
    assert {f.finding_id: f.user_action for f in sess.findings}[fid] == "PENDING"
    assert len(view.document_view.extraSelections()) == 7
