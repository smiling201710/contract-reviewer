"""Đồ thị rà soát LangGraph (Module 4, F29): interrupt hỏi người dùng, checkpoint, chạy tiếp."""

import asyncio
import os
import socket
import subprocess
import sys

import pytest
from cr_client.ai_agent.checkpoint import (
    delete_threads,
    has_checkpoint,
    make_serializer,
    open_checkpointer,
)
from cr_client.ai_agent.fake_host import FakeHostClient
from cr_client.ai_agent.review_graph import (
    PipelineEvents,
    PipelineInput,
    ReviewPipeline,
    UserQuestion,
    build_review_graph,
)
from cr_shared.schemas import ContractMeta
from pydantic import BaseModel

from tests.conftest import load


def make(storage, host, **kw):
    return ReviewPipeline(
        host, storage.playbooks.list(), storage.laws.list(), vectors=storage.vectors, **kw
    )


class CrashOnce(FakeHostClient):
    """Mô phỏng ứng dụng bị tắt ngang: lỗi không phải HostError ở một điều khoản, một lần."""

    def __init__(self, crash_title: str, **kw):
        super().__init__(**kw)
        self.crash_title = crash_title
        self.crashed = False

    async def infer(self, request):
        if (
            request.task == "AUDIT_CLAUSE"
            and not self.crashed
            and request.clause.title.startswith(self.crash_title)
        ):
            self.crashed = True
            raise RuntimeError("tắt ngang")
        return await super().infer(request)


class Disagree(FakeHostClient):
    """Mô hình xếp hợp đồng dịch vụ thành mua bán: khác nhận diện theo tiêu đề -> phải hỏi."""

    @staticmethod
    def _classify(request):
        return {"contract_type": "SALE", "is_commercial": True, "parties": []}


def test_graph_has_expected_nodes_and_clause_loop(storage):
    graph = build_review_graph(make(storage, FakeHostClient())._deps(PipelineEvents())).compile()
    nodes = set(graph.get_graph().nodes)
    assert {"health", "classify", "confirm", "rules", "missing", "prepare"} <= nodes
    assert {"audit_clause", "finalize"} <= nodes
    sub = graph.get_graph(xray=1).nodes
    assert {"audit_clause:audit", "audit_clause:verify", "audit_clause:accept"} <= set(sub)


def test_interrupt_asks_party_when_not_chosen(storage):
    paras, clauses = load("hd_dich_vu")
    asked: list[UserQuestion] = []

    async def ask(q: UserQuestion) -> ContractMeta:
        asked.append(q)
        return q.proposed.model_copy(update={"our_party": "B"})

    r = asyncio.run(
        make(storage, FakeHostClient()).run(
            PipelineInput(paras, clauses, our_party=None), ask_user=ask
        )
    )
    assert len(asked) == 1 and asked[0].ask_party and not asked[0].ask_type
    assert asked[0].proposed.contract_type == "SERVICE"
    assert r.meta.our_party == "B"


def test_interrupt_asks_type_when_model_and_title_disagree(storage):
    paras, clauses = load("hd_dich_vu")
    asked: list[UserQuestion] = []

    async def ask(q):
        asked.append(q)
        return q.proposed.model_copy(update={"contract_type": "SERVICE"})

    host = Disagree()
    r = asyncio.run(
        make(storage, host).run(PipelineInput(paras, clauses, our_party="A"), ask_user=ask)
    )
    assert asked and asked[0].ask_type and not asked[0].ask_party
    assert "không khớp" in asked[0].reasons[0]
    assert r.meta.contract_type == "SERVICE" and r.meta.our_party == "A"
    # Playbook dịch vụ được dùng sau khi người dùng sửa: luật cứng thấy đủ 6 lỗi như thường
    assert sum(f.source == "RULE" for f in r.findings) == 6


def test_user_meta_skips_question_and_no_ask_user_uses_proposal(storage):
    paras, clauses = load("hd_dich_vu")
    meta = ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A")
    called = []

    async def ask(q):
        called.append(q)
        return q.proposed

    asyncio.run(make(storage, Disagree()).run(PipelineInput(paras, clauses, meta), ask_user=ask))
    assert called == []  # người dùng đã chọn loại + bên: không hỏi
    # không có người để hỏi (chạy nền): nhận đề xuất, bên mình trung lập
    r = asyncio.run(make(storage, Disagree()).run(PipelineInput(paras, clauses, our_party=None)))
    assert r.meta.contract_type == "SALE" and r.meta.our_party == "NEUTRAL"


def test_type_given_but_party_unset_asks_only_party(storage):
    paras, clauses = load("hd_lao_dong")
    meta = ContractMeta(contract_type="LABOR", is_commercial=False, our_party="NEUTRAL")
    asked = []

    async def ask(q):
        asked.append(q)
        return q.proposed.model_copy(update={"our_party": "A"})

    r = asyncio.run(
        make(storage, Disagree()).run(PipelineInput(paras, clauses, meta, None), ask_user=ask)
    )
    assert asked[0].ask_party and not asked[0].ask_type
    assert (r.meta.contract_type, r.meta.our_party) == ("LABOR", "A")


def test_resume_after_crash_only_runs_unfinished_clauses(storage, tmp_path):
    """Tiêu chí M4: tắt giữa chừng rồi chạy tiếp không gọi lại node đã xong."""
    paras, clauses = load("hd_dich_vu")
    db = tmp_path / "checkpoints.db"
    host = CrashOnce("Điều 5")
    seen: list = []
    events = PipelineEvents(on_findings=seen.extend)

    async def first():
        async with open_checkpointer(db) as cp:
            await make(storage, host).run(
                PipelineInput(paras, clauses, our_party="A"),
                events,
                checkpointer=cp,
                thread_id="review:7",
            )

    with pytest.raises(RuntimeError):
        asyncio.run(first())
    assert has_checkpoint(db, "review:7")
    audits_before = [c.clause.title for c in host.calls if c.task == "AUDIT_CLAUSE"]
    assert len(audits_before) < 9  # chưa rà soát xong

    host2 = FakeHostClient()  # "mở lại ứng dụng": kết nối, đối tượng mới

    async def again():
        async with open_checkpointer(db) as cp:
            return await make(storage, host2).resume(
                "review:7", cp, PipelineEvents(on_findings=seen.extend), already=list(seen)
            )

    r = asyncio.run(again())
    redo = [c.clause.title for c in host2.calls if c.task == "AUDIT_CLAUSE"]
    assert any(t.startswith("Điều 5") for t in redo)
    assert len(redo) == 9 - len(audits_before)  # chỉ những điều khoản chưa xong
    assert not [c for c in host2.calls if c.task in ("CLASSIFY", "MISSING_CLAUSE")]
    ids = [f.finding_id for f in r.findings]
    assert len(ids) == len(set(ids))
    assert {f.finding_id for f in seen} == set(ids)  # UI nhận đủ, không trùng mã
    full = asyncio.run(
        make(storage, FakeHostClient()).run(PipelineInput(paras, clauses, our_party="A"))
    )
    key = lambda f: (f.category, f.exact_quote)  # noqa: E731
    assert sorted(map(key, r.findings)) == sorted(map(key, full.findings))
    assert [m.category for m in r.missing] == [m.category for m in full.missing]


def test_resume_when_closed_during_question(storage, tmp_path):
    """Ứng dụng bị đóng khi hộp thoại hỏi người dùng đang mở: lần sau hỏi lại rồi chạy tiếp."""
    paras, clauses = load("hd_mua_ban")
    db = tmp_path / "cp.db"

    async def closed(q):
        raise asyncio.CancelledError

    async def first():
        async with open_checkpointer(db) as cp:
            await make(storage, FakeHostClient()).run(
                PipelineInput(paras, clauses, our_party=None),
                checkpointer=cp,
                thread_id="review:3",
                ask_user=closed,
            )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(first())
    host = FakeHostClient()

    async def ask(q):
        return q.proposed.model_copy(update={"our_party": "B"})

    async def again():
        async with open_checkpointer(db) as cp:
            return await make(storage, host).resume("review:3", cp, ask_user=ask)

    r = asyncio.run(again())
    assert r.meta.our_party == "B" and r.meta.contract_type == "SALE"
    assert not [c for c in host.calls if c.task == "CLASSIFY"]  # đã phân loại trước khi hỏi
    delete_threads(db, ["review:3"])
    assert not has_checkpoint(db, "review:3")


class Foreign(BaseModel):
    x: int = 1


def test_checkpoint_deserialization_is_allowlisted():
    serde = make_serializer()
    ok = serde.loads_typed(
        serde.dumps_typed(ContractMeta(contract_type="SALE", is_commercial=True, our_party="A"))
    )
    assert isinstance(ok, ContractMeta)
    other = serde.loads_typed(serde.dumps_typed(Foreign()))
    assert not isinstance(other, Foreign)  # kiểu lạ trong checkpoint không được dựng lại


def test_langsmith_tracing_forced_off():
    env = {**os.environ, "LANGSMITH_TRACING": "true", "LANGSMITH_API_KEY": "lsv2_dummy"}
    code = (
        "import cr_client, os\n"
        "from langsmith import utils\n"
        "print(os.environ['LANGSMITH_TRACING'], 'LANGSMITH_API_KEY' in os.environ,"
        " utils.tracing_is_enabled())"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
    )
    assert out.stdout.split() == ["false", "False", "False"]


def test_no_outbound_connection_during_review(storage, monkeypatch):
    """Đồ thị rà soát với máy chủ giả không mở kết nối mạng ra ngoài (LangSmith, telemetry)."""
    attempts = []
    real = socket.socket.connect

    def guard(self, address):
        # asyncio trên Windows tự nối một cặp socket qua 127.0.0.1 (socketpair): không tính
        if not (isinstance(address, tuple) and address[0] in ("127.0.0.1", "::1")):
            attempts.append(address)
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", guard)
    paras, clauses = load("hd_dich_vu")
    r = asyncio.run(
        make(storage, FakeHostClient()).run(PipelineInput(paras, clauses, our_party="A"))
    )
    assert r.findings and attempts == []


def test_missing_code_accepts_what_real_models_return():
    """Spike S3: mô hình thật trả "[rule:11]" thay vì "FORCE_MAJEURE" cho MISSING_CLAUSE."""
    from cr_client.ai_agent.review_graph import _missing_code
    from cr_client.knowledge import PlaybookRule

    rule = PlaybookRule(
        id=11, category="FORCE_MAJEURE", rule_title="Bất khả kháng", standard_position="x"
    )
    by = {"FORCE_MAJEURE": rule}
    for raw in ("FORCE_MAJEURE", "[FORCE_MAJEURE]", "rule:11", "[rule:11]", " force_majeure "):
        assert _missing_code(raw, by) == "FORCE_MAJEURE", raw
    assert _missing_code("DISPUTE", by) == "DISPUTE"
