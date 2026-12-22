"""Agent hỏi đáp (F24/F29): ReAct, công cụ chỉ đọc, giới hạn bước/thời gian, trích dẫn."""

import asyncio
import json

import pytest
from cr_client.ai_agent.checkpoint import open_checkpointer
from cr_client.ai_agent.fake_host import FakeHostClient
from cr_client.ai_agent.host_client import HttpHostClient
from cr_client.ai_agent.qa_agent import GAVE_UP, MAX_STEPS, QAAgent, trim_history
from cr_client.ai_agent.review_graph import PipelineInput, ReviewPipeline
from cr_client.ai_agent.tools import TOOLS, ToolBox, ToolContext, tool_specs
from cr_shared.schemas import ChatMessage, ChatResponse, ToolCall
from pydantic import ValidationError

from tests.conftest import load
from tools.fake_host_server import FakeHostServer


@pytest.fixture
def session(storage):
    """Hợp đồng dịch vụ đã rà soát xong bằng máy chủ giả."""
    paras, clauses = load("hd_dich_vu")
    pbs, laws = storage.playbooks.list(), storage.laws.list()
    r = asyncio.run(
        ReviewPipeline(FakeHostClient(), pbs, laws).run(
            PipelineInput(paras, clauses, our_party="A")
        )
    )
    findings = list(r.findings)
    new: list = []

    def ctx(host):
        def on_new(items):
            new.extend(items)
            findings.extend(items)

        return ToolContext(paras, clauses, r.meta, lambda: findings, pbs, laws, host, on_new)

    return {"ctx": ctx, "findings": findings, "new": new, "paras": paras, "clauses": clauses}


def ask(agent, text):
    return asyncio.run(agent.ask(text))


def test_tool_specs_are_fixed_and_schemas_generated():
    specs = tool_specs()
    assert [s.name for s in specs] == list(TOOLS)
    assert len(specs) == 7
    get_clause = next(s for s in specs if s.name == "get_clause")
    assert get_clause.parameters["required"] == ["clause_id"]
    # tên ngoài danh sách cố định không tạo được thành lời gọi công cụ
    with pytest.raises(ValidationError):
        ToolCall(name="run_shell", arguments={})


def test_answer_cites_verbatim_text_found_by_tools(session):
    host = FakeHostClient()
    a = ask(QAAgent(host, session["ctx"](host)), "Thời hạn thanh toán là bao lâu?").answer
    assert a is not None and not a.gave_up
    assert a.tools == ["search_clauses", "get_clause"] and a.steps == 2
    cite = a.citations[0]
    assert cite.span is not None and cite.clause_id == "c03"
    assert "60 ngày" in cite.quote
    # máy chủ chỉ nhận lịch sử hội thoại + kết quả công cụ, không bao giờ cả hợp đồng
    full = "\n".join(p.text for p in session["paras"])
    for req in host.chat_calls:
        assert sum(len(m.content) for m in req.messages) < len(full)


def test_list_findings_and_lookup_law(session):
    host = FakeHostClient()
    agent = QAAgent(host, session["ctx"](host))
    a = ask(agent, "Hợp đồng có những rủi ro gì?").answer
    assert a.tools == ["list_findings"] and a.citations[0].span is not None
    b = ask(agent, "Căn cứ luật về mức phạt vi phạm?").answer
    assert b.tools == ["lookup_law"] and "Điều " in b.text
    looked_up = [m.content for m in host.chat_calls[-1].messages if m.role == "tool"][-1]
    assert "LTM2005-301" in looked_up and "BLDS2015-418" in looked_up  # cả hai căn cứ về mức phạt
    # nhiều lượt: câu hỏi thứ hai vẫn mang theo lịch sử câu hỏi trước
    assert any(m.content == "Hợp đồng có những rủi ro gì?" for m in host.chat_calls[-1].messages)


def test_ask_user_interrupt_survives_restart(session, tmp_path):
    db = tmp_path / "checkpoints.db"
    host = FakeHostClient()

    async def first():
        async with open_checkpointer(db) as cp:
            return await QAAgent(host, session["ctx"](host), checkpointer=cp, thread_id="qa:1").ask(
                "cái này sao"
            )

    out = asyncio.run(first())
    assert out.answer is None and "điều khoản" in out.question

    async def later():  # mở lại ứng dụng: agent mới, cùng thread
        async with open_checkpointer(db) as cp:
            agent = QAAgent(host, session["ctx"](host), checkpointer=cp, thread_id="qa:1")
            waiting = await agent.waiting_question()
            return waiting, await agent.ask("điều khoản thanh toán")

    waiting, out = asyncio.run(later())
    assert waiting == "Bạn muốn hỏi về điều khoản hay nội dung nào?"
    assert out.answer.tools[0] == "ask_user" and out.answer.citations[0].clause_id == "c03"


def test_loop_is_capped_at_max_steps(session):
    host = FakeHostClient(chat_mode="loop")
    a = ask(QAAgent(host, session["ctx"](host)), "Thời hạn thanh toán là bao lâu?").answer
    assert a.gave_up and a.text.startswith(GAVE_UP)
    assert a.steps == MAX_STEPS and len(host.chat_calls) == MAX_STEPS


def test_timeout_gives_up_instead_of_hanging(session):
    class Slow(FakeHostClient):
        async def chat(self, request):
            await asyncio.sleep(5)
            return await super().chat(request)

    host = Slow()
    agent = QAAgent(host, session["ctx"](host), timeout=0.3)
    a = asyncio.run(asyncio.wait_for(agent.ask("Thời hạn thanh toán là bao lâu?"), 3)).answer
    assert a.gave_up


def test_hallucinated_quote_is_sent_back_once(session):
    host = FakeHostClient(chat_mode="bad_quote")
    a = ask(QAAgent(host, session["ctx"](host)), "Thời hạn thanh toán là bao lâu?").answer
    assert all(c.span is not None for c in a.citations)
    feedback = [m for m in host.chat_calls[-1].messages if m.content.startswith("[Kiểm chứng]")]
    assert len(feedback) == 1 and "miễn mọi trách nhiệm" in feedback[0].content


def test_bad_tool_arguments_are_reported_to_model(session):
    host = FakeHostClient(chat_mode="bad_args")
    a = ask(QAAgent(host, session["ctx"](host)), "Thời hạn thanh toán là bao lâu?").answer
    tool_msgs = [m for m in host.chat_calls[1].messages if m.role == "tool"]
    assert "Tham số không hợp lệ" in json.loads(tool_msgs[0].content)["error"]
    assert a.citations and a.citations[0].span is not None  # tự sửa và vẫn trả lời được


def test_reaudit_proposes_pending_findings_with_new_ids(session):
    class Focused(FakeHostClient):
        def _audit(self, request):
            out = super()._audit(request)
            if request.focus:
                out["findings"].append(
                    {
                        "category": "CONFIDENTIALITY_SCOPE",
                        "risk_level": "LOW",
                        "exact_quote": "không tiết lộ thông tin",
                        "explanation": "Chưa định nghĩa thông tin mật.",
                        "legal_basis": None,
                        "suggested_text": None,
                    }
                )
            return out

    host = Focused()
    before = {f.finding_id for f in session["findings"]}
    a = ask(QAAgent(host, session["ctx"](host)), "rà soát lại điều khoản bảo mật").answer
    assert a.tools == ["search_clauses", "reaudit_clause"]
    assert [f.category for f in session["new"]] == ["CONFIDENTIALITY_SCOPE"]
    new = session["new"][0]
    assert new.user_action == "PENDING" and new.finding_id not in before
    assert next(c for c in host.calls if c.focus).focus == "rà soát lại điều khoản bảo mật"


def test_toolbox_rejects_unknown_clause_and_truncates(session):
    box = ToolBox(session["ctx"](None))
    out = json.loads(
        asyncio.run(box.run(ToolCall(name="get_clause", arguments={"clause_id": "c99"})))
    )
    assert "Không có điều khoản c99" in out["error"]
    out = json.loads(
        asyncio.run(
            box.run(ToolCall(name="reaudit_clause", arguments={"clause_id": "c02", "focus": "x"}))
        )
    )
    assert out["error"] == "Không có máy chủ suy luận."


def test_trim_history_starts_with_user():
    msgs = []
    for i in range(20):
        msgs += [
            ChatMessage(role="user", content=f"q{i}"),
            ChatMessage(
                role="assistant",
                tool_calls=[ToolCall(name="search_clauses", arguments={"query": "x"})],
            ),
            ChatMessage(role="tool", tool_name="search_clauses", content="{}"),
        ]
    out = trim_history(msgs)
    assert len(out) <= 24 and out[0].role == "user"


def test_rogue_tool_name_from_host_is_rejected(session):
    """Prompt injection khiến mô hình đòi công cụ ngoài danh sách: client từ chối, không chạy gì."""
    server = FakeHostServer(token="t", rogue_tool="run_shell")
    server.start()
    try:
        host = HttpHostClient(server.url, "t", retries=1)
        a = ask(QAAgent(host, session["ctx"](host)), "Thời hạn thanh toán là bao lâu?").answer
        assert a.gave_up and "sai lược đồ" in a.text
        asyncio.run(host.aclose())
    finally:
        server.shutdown()
    with pytest.raises(ValidationError):
        ChatResponse.model_validate(
            {
                "request_id": "x",
                "model": "m",
                "prompt_version": "1",
                "message": {"role": "assistant", "tool_calls": [{"name": "run_shell"}]},
                "usage": {"prompt_tokens": 0, "output_tokens": 0, "latency_ms": 0},
            }
        )


def test_chat_over_http_end_to_end(session):
    server = FakeHostServer(token="t")
    server.start()
    try:
        host = HttpHostClient(server.url, "t")
        a = ask(QAAgent(host, session["ctx"](host)), "Thời hạn thanh toán là bao lâu?").answer
        asyncio.run(host.aclose())
    finally:
        server.shutdown()
    assert a.citations[0].span is not None
