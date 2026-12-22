"""Các bộ phận của pipeline: kiểm chứng trích dẫn, RAG, gộp kết quả, đóng gói yêu cầu."""

import asyncio

import pytest
from cr_client.ai_agent.fake_host import FakeHostClient, hash_embed
from cr_client.ai_agent.merger import FindingMerger
from cr_client.ai_agent.rag import BM25, Retriever, knowledge_items, tokenize
from cr_client.ai_agent.request_builder import (
    audit_request,
    cache_key,
    guess_meta,
    outline_clause,
    retry_feedback,
)
from cr_client.ai_agent.verifier import QuoteVerifier, numbers
from cr_client.knowledge import load_default_laws, load_default_playbooks, select_playbook
from cr_shared.schemas import ContextItem, ContractMeta, RiskFinding, Span

from tests.conftest import load


@pytest.fixture(scope="module")
def dich_vu():
    paras, clauses = load("hd_dich_vu")
    return {p.paragraph_id: p for p in paras}, {c.title.split(".")[0]: c for c in clauses}


# ====================================================================== verifier
@pytest.mark.parametrize(
    ("clause", "quote", "expected", "min_score"),
    [
        ("Điều 3", "trong vòng 60 ngày", "trong vòng 60 ngày", 100),
        ("Điều 3", "Trong vòng 60 ngày", "trong vòng 60 ngày", 99),  # viết hoa chữ đầu
        (
            "Điều 3",
            "thanh toan cho Ben B trong vong 60 ngay",
            "thanh toán cho Bên B trong vòng 60 ngày",
            95,
        ),
        (
            "Điều 5",
            "Phạt 15% giá trị phần nghĩa vụ vi phạm",
            "phạt 15% giá trị phần nghĩa vụ bị vi phạm",
            90,
        ),
        ("Điều 8", "“thông tin mật”", '"thông tin mật"', 100),  # nháy cong ↔ thẳng
        ("Điều 6", "khong chiu trach nhiem", "không chịu trách nhiệm", 95),  # gốc là NFD
        (
            "Điều 3",
            "Sau khi nghiệm thu, trong vòng 60 ngày",
            "Sau khi nghiệm thu, trong vòng 60 ngày",
            100,
        ),  # ô bảng
    ],
)
def test_verifier_locates_imperfect_quotes(dich_vu, clause, quote, expected, min_score):
    by_id, clauses = dich_vu
    v = QuoteVerifier().locate(quote, clauses[clause], by_id)
    assert v.verified and v.matched_text == expected and v.score >= min_score
    assert by_id[v.span.paragraph_id].text[v.span.start : v.span.end] == expected


@pytest.mark.parametrize(
    ("clause", "quote"),
    [
        ("Điều 5", "phạt 16% giá trị"),  # sai con số: tuyệt đối không gắn vào "phạt 15%"
        ("Điều 3", "trong vòng 90 ngày"),
        ("Điều 3", "Bên A từ bỏ mọi quyền khiếu nại đối với Bên B"),  # bịa
        ("Điều 5", "trong vòng 60 ngày"),  # có thật nhưng ở điều khoản khác
        ("Điều 3", "   "),
    ],
)
def test_verifier_rejects_wrong_quotes(dich_vu, clause, quote):
    by_id, clauses = dich_vu
    v = QuoteVerifier().locate(quote, clauses[clause], by_id)
    assert not v.verified and v.span is None and v.score < 90


def test_numbers_helper():
    assert numbers("phạt 15% trong 1.200.000 đồng, lãi 0,05%") == ["15", "1.200.000", "0,05"]


# ====================================================================== RAG
def _items(ctype):
    pbs = load_default_playbooks()
    n = 0
    for pb in pbs:
        for r in pb.rules:
            n += 1
            r.id = n
    laws = load_default_laws()
    for i, a in enumerate(laws, start=1):
        a.id = i
    _, rules = select_playbook(pbs, ctype)
    return knowledge_items(rules, laws, ctype)


def test_tokenize_adds_syllable_bigrams():
    assert tokenize("Chậm trả tiền") == ["chậm", "trả", "tiền", "chậm_trả", "trả_tiền"]


def test_bm25_ranks_relevant_first():
    bm = BM25(["phạt vi phạm hợp đồng", "thanh toán chậm trả", "bảo mật thông tin"])
    s = bm.scores("chậm trả tiền")
    assert s.index(max(s)) == 1 and s[2] == 0


@pytest.mark.parametrize("vector", [False, True], ids=["bm25", "hybrid"])
def test_late_payment_query_finds_rule_in_top3(vector):
    """Tiêu chí mini-lab M5: "chậm trả tiền" -> quy tắc lãi chậm thanh toán trong top 3."""
    items = _items("SALE")
    search = None
    if vector:
        vecs = {(i.kind, i.item_id): hash_embed(i.text) for i in items}

        def search(q, allowed, k):
            def cos(a, b):
                return sum(x * y for x, y in zip(a, b, strict=True))

            ranked = sorted(allowed, key=lambda key: -cos(q, vecs[key]))
            return [(kind, iid, cos(q, vecs[(kind, iid)])) for kind, iid in ranked[:k]]

    r = Retriever(items, search)
    top = r.search("chậm trả tiền", hash_embed("chậm trả tiền") if vector else None, k=3)
    assert "Lãi chậm thanh toán" in [t.text.split(": ")[0].split("] ")[-1] for t in top]


def test_retriever_filters_by_contract_type():
    labor = _items("LABOR")
    texts = " ".join(i.text for i in labor)
    assert "Thời gian thử việc" in texts and "Luật Thương mại" not in " ".join(
        i.text for i in labor if i.kind == "LAW_ARTICLE"
    )
    service = _items("SERVICE")
    assert not any("Bộ luật Lao động" in i.text for i in service if i.kind == "LAW_ARTICLE")
    assert len(Retriever(service).search("phạt vi phạm 15%")) <= 6
    assert Retriever([]).search("x") == []


# ====================================================================== merger
def F(fid, source, cat, pid, s, e, level="MEDIUM"):
    span = Span(paragraph_id=pid, start=s, end=e) if pid else None
    return RiskFinding(
        finding_id=fid,
        clause_id="c01",
        source=source,
        risk_level=level,
        category=cat,
        exact_quote=f"q{s}",
        span=span,
        explanation="x",
    )


def test_merger_prefers_rule_and_dedupes():
    m = FindingMerger()
    assert m.add(F("r", "RULE", "PENALTY", "p0001", 0, 10, "HIGH")).finding_id == "r001"
    assert m.add(F("x", "LLM", "PENALTY", "p0001", 5, 20)) is None  # trùng vị trí, cùng nhóm
    assert m.add(F("x", "LLM", "LIABILITY", "p0001", 5, 20)).finding_id == "f002"  # khác nhóm
    assert m.add(F("x", "LLM", "PAYMENT", None, 0, 0)).finding_id == "f003"  # chưa kiểm chứng
    assert m.add(F("x", "LLM", "PAYMENT", None, 0, 0)) is None  # trùng nguyên văn
    # Playbook và mô hình đặt tên khác nhau cho cùng một rủi ro: chỉ giữ của luật cứng
    assert m.add(F("r", "RULE", "PROBATION_SALARY", "p0002", 0, 10)) is not None
    assert m.add(F("x", "LLM", "SALARY", "p0002", 0, 10)) is None
    assert m.add(F("r", "RULE", "CROSS_REFERENCE", "p0002", 20, 30)) is not None
    assert m.add(F("x", "LLM", "REFERENCE", "p0002", 20, 30)) is None
    m.findings = m.findings[:3]
    order = {"p0001": 0}
    assert [f.finding_id for f in m.sorted(order)] == ["r001", "f002", "f003"]


# ====================================================================== request builder
def test_requests_and_cache_key():
    paras, clauses = load("hd_dich_vu")
    outline = outline_clause(paras, clauses)
    assert (
        "HỢP ĐỒNG CUNG CẤP DỊCH VỤ" in outline.text and "Điều 9. Điều khoản chung" in outline.text
    )
    assert guess_meta(outline.text).contract_type == "SERVICE"
    assert guess_meta("HỢP ĐỒNG LAO ĐỘNG").is_commercial is False
    assert guess_meta("Biên bản ghi nhớ").contract_type == "OTHER"

    meta = ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A")
    ctx = [ContextItem(kind="LAW_ARTICLE", ref_id=f"law:{i}", text="x") for i in range(9)]
    a = audit_request(meta, clauses[3], ctx)
    b = audit_request(meta, clauses[3], ctx)
    assert len(a.context) == 6 and a.request_id != b.request_id
    assert cache_key(a, "FAKE") == cache_key(b, "FAKE")  # request_id không ảnh hưởng khóa
    assert cache_key(a, "FAKE") != cache_key(a, "HOST:model-2")
    assert cache_key(a, "FAKE") != cache_key(audit_request(meta, clauses[4], ctx), "FAKE")
    fb = retry_feedback(["a" * 500] * 9)
    assert len(fb) <= 1000 and fb.count("“") == 5


def test_fake_host_contract():
    host = FakeHostClient()
    h = asyncio.run(host.health())
    assert h.api_version == "1" and h.embed_model
    e = asyncio.run(host.embed(["chậm trả tiền", "chậm trả tiền", "bảo mật"]))
    assert e.vectors[0] == e.vectors[1] != e.vectors[2]
    assert abs(sum(x * x for x in e.vectors[0]) - 1) < 1e-9
