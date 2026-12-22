"""Giao diện của AI Agent: hỏi xác nhận (interrupt), chạy tiếp từ checkpoint, khung hỏi đáp."""

import asyncio

import pytest
from cr_client.ai_agent.checkpoint import has_checkpoint, open_checkpointer
from cr_client.ai_agent.fake_host import FakeHostClient
from cr_client.ai_agent.review_graph import PipelineEvents, PipelineInput
from cr_client.services import ConnectionSettings
from cr_client.ui.main_window import MainWindow
from cr_client.ui.review_view import ASK, ConfirmMetaDialog, UserQuestion, _select
from cr_shared.schemas import ContractMeta

from tests.conftest import answer_party_a, contract, doc_from_texts


@pytest.fixture
def window(qtbot, ctx):
    ctx.settings.save(ConnectionSettings(fake_latency=0.0))
    w = MainWindow(ctx)
    w.review.question_handler = answer_party_a
    qtbot.addWidget(w)
    w.show()
    yield w
    w.review.wait_for_thread()


def analyze(view, qtbot, timeout=10_000):
    with qtbot.waitSignal(view.analysis_stopped, timeout=timeout) as blocker:
        view.analyze_btn.click()
    return blocker.args[0]


def test_party_question_is_asked_and_answer_used(window, qtbot, ctx):
    view = window.review
    assert view.party_box.currentData() == ASK  # mặc định: hỏi khi phân tích
    asked = []

    def handler(q):
        asked.append(q)
        return q.proposed.model_copy(update={"our_party": "B"})

    view.question_handler = handler
    view.open_document(contract("hd_mua_ban"))
    assert analyze(view, qtbot) == "finished"
    assert asked and asked[0].ask_party
    assert view.party_box.currentData() == "B" and view.meta.our_party == "B"
    sess = ctx.storage.sessions.get(view.session_id)
    assert sess.our_party == "B" and sess.status == "COMPLETED"
    # xong thì checkpoint của đồ thị rà soát được xóa
    assert not has_checkpoint(ctx.storage.checkpoint_path, f"review:{view.session_id}")


def test_cancelling_question_cancels_analysis_and_keeps_checkpoint(window, qtbot, ctx):
    view = window.review
    view.question_handler = lambda q: None  # người dùng bấm "Hủy phân tích"
    view.open_document(contract("hd_lao_dong"))
    assert analyze(view, qtbot) == "cancelled"
    assert view.resumable and view.resume_btn.isVisible()
    view.question_handler = answer_party_a
    with qtbot.waitSignal(view.analysis_stopped, timeout=10_000) as blocker:
        view.resume_btn.click()
    assert blocker.args[0] == "finished"
    assert view.meta.our_party == "A"
    assert ctx.storage.sessions.get(view.session_id).status == "COMPLETED"


def test_confirm_dialog_prefills_proposal(qtbot):
    q = UserQuestion(
        text="Xác nhận",
        proposed=ContractMeta(contract_type="SALE", is_commercial=True, our_party="NEUTRAL"),
        ask_type=True,
        ask_party=True,
        reasons=["a", "b"],
    )
    from PySide6.QtWidgets import QWidget

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(800, 600)
    dlg = ConfirmMetaDialog(q, host)
    assert dlg.meta() == q.proposed
    _select(dlg.party_box, "B")
    _select(dlg.type_box, "SERVICE")
    assert (dlg.meta().our_party, dlg.meta().contract_type) == ("B", "SERVICE")


def test_reopened_crashed_session_can_be_resumed(window, qtbot, ctx):
    """Ứng dụng tắt giữa lúc rà soát: mở lại từ Lịch sử, bấm "Tiếp tục phân tích"."""
    svc = ctx.review
    doc = svc.load_document(contract("hd_dich_vu"))
    sid = svc.start_session(doc, "FAKE", None)

    class Crash(FakeHostClient):
        async def infer(self, request):
            if request.task == "AUDIT_CLAUSE" and request.clause.title.startswith("Điều 8"):
                raise RuntimeError("tắt ngang")
            return await super().infer(request)

    seen = []

    async def crashed_run():
        p = svc.make_pipeline(doc)
        p.host = Crash()
        async with open_checkpointer(ctx.storage.checkpoint_path) as cp:
            await p.run(
                PipelineInput(doc.paragraphs, doc.clauses, our_party="A"),
                PipelineEvents(on_findings=seen.extend),
                checkpointer=cp,
                thread_id=f"review:{sid}",
            )

    with pytest.raises(RuntimeError):
        asyncio.run(crashed_run())
    svc.record_findings(sid, seen)
    assert ctx.storage.sessions.mark_interrupted() == 1  # như lần mở ứng dụng kế tiếp

    view = window.review
    assert view.open_session(sid)
    assert view.resumable and view.resume_btn.isVisible() and "chạy tiếp" in view.status.text()
    n_before = len(view.risk_panel.findings())
    with qtbot.waitSignal(view.analysis_stopped, timeout=10_000) as blocker:
        view.resume_btn.click()
    assert blocker.args[0] == "finished"
    ids = [f.finding_id for f in view.risk_panel.findings()]
    assert len(ids) == len(set(ids)) and len(ids) > n_before
    stored = ctx.storage.sessions.get(sid)
    assert stored.status == "COMPLETED" and len(stored.findings) == len(ids)
    assert not view.resume_btn.isVisible()


def test_chat_panel_answers_with_clickable_citation_and_is_saved(window, qtbot, ctx):
    view = window.review
    view.open_document(contract("hd_dich_vu"))
    assert not view.chat_panel.send_btn.isEnabled()  # chưa phân tích thì chưa hỏi được
    assert analyze(view, qtbot) == "finished"
    view.show_side("chat")
    assert view.side_stack.currentWidget() is view.chat_panel
    assert view.chat_panel.send_btn.isEnabled()
    view.chat_panel.input.setText("Thời hạn thanh toán là bao lâu?")
    view.chat_panel.send_btn.click()
    qtbot.waitUntil(lambda: not view.chatting, timeout=10_000)
    html = view.chat_panel.view.toPlainText()
    assert "60 ngày" in html and "2 bước tra cứu" in html
    cite = view.chat_panel.citations()[0]
    view.chat_panel.citation_clicked.emit(cite)
    assert view.document_view.text_at(cite.span) == cite.quote
    sid = view.session_id
    roles = [m.role for m in ctx.review.chat_history(sid)]
    assert roles == ["user", "assistant"]
    # hỏi mơ hồ -> agent hỏi lại -> trả lời ở ô nhập
    view.ask_agent("cái này sao")
    qtbot.waitUntil(lambda: not view.chatting, timeout=10_000)
    assert view.chat_panel.waiting_question
    view.ask_agent("điều khoản thanh toán")
    qtbot.waitUntil(lambda: not view.chatting, timeout=10_000)
    assert view.chat_panel.waiting_question is None
    # mở lại phiên: lịch sử hỏi đáp hiện lại
    window.review.open_document(contract("hd_mua_ban"))
    assert view.chat_panel.view.toPlainText() == ""
    view.open_session(sid)
    assert "60 ngày" in view.chat_panel.view.toPlainText()
    assert [m.role for m in ctx.review.chat_history(sid)] == [
        "user",
        "assistant",
        "user",
        "question",
        "user",
        "assistant",
    ]


CANARY = "CANARY-7f3a9c Bên B phải trả phạt 20% giá trị hợp đồng"


def test_deleting_session_erases_contract_text_everywhere(qtbot, ctx, tmp_path):
    """Kế hoạch mục rủi ro: checkpoint + hội thoại + cache chứa nội dung HĐ -> xóa cùng phiên."""
    import docx

    paras, _clauses = doc_from_texts(
        [
            "HỢP ĐỒNG DỊCH VỤ",
            "Điều 1. Phạt vi phạm",
            CANARY + ".",
            "Điều 2. Thanh toán",
            "Bên A thanh toán trong vòng 45 ngày.",
        ]
    )
    path = tmp_path / "canary.docx"
    d = docx.Document()
    for p in paras:
        d.add_paragraph(p.text)
    d.save(path)

    ctx.settings.save(ConnectionSettings(fake_latency=0.0))
    w = MainWindow(ctx)
    w.review.question_handler = answer_party_a
    qtbot.addWidget(w)
    view = w.review
    view.open_document(path)
    assert analyze(view, qtbot) == "finished"
    view.ask_agent("Mức phạt vi phạm là bao nhiêu?")
    qtbot.waitUntil(lambda: not view.chatting, timeout=10_000)
    sid = view.session_id
    data = ctx.storage.data_dir
    marker = b"CANARY-7f3a9c"

    def leaked() -> list[str]:
        out = []
        for f in data.rglob("*"):
            if f.is_file() and marker in f.read_bytes():
                out.append(f.name)
        return out

    assert leaked()  # trước khi xóa: có trong app.db/checkpoints.db/bản sao .docx
    view.open_document(contract("hd_mua_ban"))  # không còn mở tài liệu canary
    ctx.review.delete_session(sid)
    with ctx.storage.engine.connect() as c:
        c.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    assert leaked() == []
    w.review.wait_for_thread()
