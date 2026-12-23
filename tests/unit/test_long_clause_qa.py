"""Hỏi đáp trên điều khoản dài và hội thoại dài: không cắt mất nội dung mà không báo."""

import asyncio
import json

from cr_client.ai_agent.fake_host import FakeHostClient
from cr_client.ai_agent.qa_agent import (
    DROPPED,
    MAX_HISTORY_CHARS,
    QAAgent,
    trim_history,
    unread_parts,
)
from cr_client.ai_agent.tools import (
    PART_CHARS,
    TOOL_RESULT_CHARS,
    ToolBox,
    ToolContext,
    split_parts,
)
from cr_client.knowledge import load_default_laws, load_default_playbooks
from cr_shared.schemas import (
    ChatMessage,
    ChatResponse,
    ContractMeta,
    RiskFinding,
    ToolCall,
    Usage,
)

from tests.conftest import doc_from_texts

META = ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A")
SECRET = "Bên B giữ lại 7% giá trị nghiệm thu trong 18 tháng để bảo đảm chất lượng"
FILLER = "Các bên phối hợp thực hiện công việc theo kế hoạch đã thống nhất, đúng tiến độ. " * 3


def _ctx(filler=22, findings=()):
    texts = ["HỢP ĐỒNG DỊCH VỤ", "Điều 1. Phạm vi", "Bên B cung cấp dịch vụ bảo trì."]
    texts += ["Điều 2. Bảo đảm", *[FILLER] * filler, SECRET + "."]
    paras, clauses = doc_from_texts(texts)
    ctx = ToolContext(
        paras, clauses, META, lambda: list(findings), load_default_playbooks(), load_default_laws()
    )
    return ctx


def _call(box, tool, **args):
    raw = asyncio.run(box.run(ToolCall(name=tool, arguments=args)))
    assert len(raw) <= TOOL_RESULT_CHARS
    return json.loads(raw)


def test_split_parts_loses_nothing():
    for text in (FILLER * 60, "một hai ba " * 2000, "x" * 12000, "ngắn"):
        parts = split_parts(text)
        assert "".join(parts) == text and all(0 < len(p) <= PART_CHARS for p in parts)


def test_end_of_a_long_clause_can_be_read_and_found():
    box = ToolBox(_ctx())
    long = max(box.clauses.values(), key=lambda c: len(c.text))
    assert len(long.text) > PART_CHARS
    first = _call(box, "get_clause", clause_id=long.clause_id)
    assert SECRET not in first["text"] and first["parts"] == 2 and "part=2" in first["note"]
    last = _call(box, "get_clause", clause_id=long.clause_id, part=2)
    assert SECRET in last["text"] and "note" not in last
    assert "error" in _call(box, "get_clause", clause_id=long.clause_id, part=3)
    hit = _call(box, "search_clauses", query="giữ lại 7% giá trị nghiệm thu 18 tháng")["results"][0]
    assert (hit["clause_id"], hit["part"]) == (long.clause_id, 2)


def test_short_clause_answer_is_unchanged():
    box = ToolBox(_ctx())
    r = _call(box, "get_clause", clause_id="c01")
    assert set(r) == {"clause_id", "title", "text"}


def _user(t):
    return ChatMessage(role="user", content=t)


def _tool(data, name="get_clause"):
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    return ChatMessage(role="tool", tool_name=name, content=text)


def _part(i, n=3, size=5000):
    return _tool({"clause_id": "c02", "title": "Điều 2", "part": i, "parts": n, "text": "x" * size})


def test_history_stays_within_the_context_window_and_keeps_the_question():
    old = [_user("câu cũ"), _tool("y" * 5000), ChatMessage(role="assistant", content="trả lời")]
    msgs = [*old, _user("câu hỏi mới"), _part(1), _part(2), _part(3)]
    sent = trim_history(msgs)
    assert sum(len(m.content) for m in sent) <= MAX_HISTORY_CHARS
    assert sent[0].content == "câu hỏi mới"
    assert [m.content == DROPPED for m in sent[1:]] == [True, False, False]
    assert trim_history([_user("a"), _part(1)]) == [_user("a"), _part(1)]


def test_unread_parts_are_reported():
    q = _user("hỏi")
    assert unread_parts([q, _part(1, 2, 100), _part(2, 2, 100)]) == []
    assert unread_parts([q, _part(1)]) == ["Điều 2: đọc phần 1 trên tổng số 3 phần"]
    assert unread_parts([q, _part(1), _part(2), _part(3)]) == [
        "Điều 2: đọc phần 2, 3 trên tổng số 3 phần"
    ]
    short = _tool({"clause_id": "c01", "title": "Điều 1", "text": "đủ"})
    assert unread_parts([q, short]) == []
    listed = _tool({"findings": [{}], "total": 9}, "list_findings")
    assert unread_parts([q, listed]) == ["Danh sách rủi ro: xem 1/9 mục"]
    # câu hỏi trước đọc thiếu không ảnh hưởng câu hỏi này
    assert unread_parts([q, _part(1), _user("hỏi tiếp"), short]) == []


def test_long_finding_list_is_shortened_not_replaced_by_an_error():
    f = RiskFinding(
        finding_id="f001",
        clause_id="c02",
        source="LLM",
        risk_level="HIGH",
        category="PAYMENT",
        exact_quote="q" * 300,
        explanation="e" * 900,
    )
    r = _call(ToolBox(_ctx(findings=[f] * 20)), "list_findings")
    assert 0 < len(r["findings"]) < 20 and r["total"] == 20 and r["truncated"]


class _Scripted(FakeHostClient):
    """Đọc các phần theo kịch bản rồi trả lời."""

    def __init__(self, clause_id, parts):
        super().__init__()
        self.clause_id, self.parts = clause_id, parts

    async def chat(self, request):
        self.chat_calls.append(request)
        done = sum(m.role == "tool" for m in request.messages)
        if done < len(self.parts):
            args = {"clause_id": self.clause_id, "part": self.parts[done]}
            msg = ChatMessage(
                role="assistant", tool_calls=[ToolCall(name="get_clause", arguments=args)]
            )
        else:
            msg = ChatMessage(role="assistant", content="Đã đọc.")
        return ChatResponse(
            request_id=request.request_id,
            model="m",
            prompt_version="p",
            message=msg,
            usage=Usage(prompt_tokens=1, output_tokens=1, latency_ms=1),
        )


def test_agent_tells_when_only_part_of_a_clause_was_read():
    ctx = _ctx()
    cid = max(ctx.clauses, key=lambda c: len(c.text)).clause_id
    # hết bước tra cứu nên không đọc tiếp được: phải nói rõ
    half = asyncio.run(QAAgent(_Scripted(cid, [1]), ctx, max_steps=2).ask("hỏi")).answer
    assert half.partial == ["Điều 2. Bảo đảm: đọc phần 1 trên tổng số 2 phần"]
    full = asyncio.run(QAAgent(_Scripted(cid, [1, 2]), ctx).ask("hỏi")).answer
    assert full.partial == [] and full.steps == 2


def test_agent_reads_the_rest_of_a_long_clause_by_itself():
    ctx = _ctx()
    cid = max(ctx.clauses, key=lambda c: len(c.text)).clause_id
    host = _Scripted(cid, [1])
    answer = asyncio.run(QAAgent(host, ctx).ask("hỏi")).answer
    assert answer.partial == [] and answer.tools == ["get_clause", "get_clause"]
    assert SECRET in host.chat_calls[-1].messages[-1].content


def test_agent_searches_before_saying_nothing_was_found():
    host = _Scripted("c01", [])  # mô hình trả lời ngay, không tra cứu
    answer = asyncio.run(QAAgent(host, _ctx()).ask("Bên B cung cấp dịch vụ gì?")).answer
    assert answer.tools == ["search_clauses", "get_clause"] and len(host.chat_calls) == 3
    assert "bảo trì" in host.chat_calls[-1].messages[-1].content


def test_agent_really_reads_the_clause_named_in_the_question():
    ctx = _ctx()
    host = _Scripted("c01", [])
    answer = asyncio.run(QAAgent(host, ctx).ask("Đọc điều 2 rồi tóm tắt")).answer
    assert answer.tools == ["get_clause", "get_clause"] and answer.partial == []
    assert SECRET in host.chat_calls[-1].messages[-1].content
