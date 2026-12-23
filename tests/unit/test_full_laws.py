"""Toàn văn các luật: đủ điều, đúng nguyên văn, tìm kiếm, bổ sung cho RAG, công cụ lookup_law."""

import asyncio
import json
import re
from datetime import date

import pytest
from cr_client.ai_agent import law_search
from cr_client.ai_agent.fake_host import FakeHostClient
from cr_client.ai_agent.law_search import (
    EXTRA_LAW_CHARS,
    EXTRA_LAW_MIN_MATCH,
    GAP,
    LawIndex,
    full_law_index,
    law_context_text,
    trim_law_text,
    with_extra_laws,
)
from cr_client.ai_agent.rag import KnowledgeItem, Retriever, knowledge_items
from cr_client.ai_agent.review_graph import PipelineInput, ReviewPipeline
from cr_client.ai_agent.tools import TOOL_RESULT_CHARS, ToolBox, ToolContext
from cr_client.knowledge import (
    LawArticle,
    load_default_laws,
    load_default_playbooks,
    load_full_laws,
    prompt_rules,
    select_playbook,
)
from cr_shared.schemas import MAX_CONTEXT_ITEMS, MAX_MESSAGE_CHARS, ContractMeta, ToolCall

from tests.conftest import load

TODAY = date(2026, 12, 22)
PENALTY = (
    "Điều 6. Phạt vi phạm\nBên vi phạm nghĩa vụ hợp đồng phải chịu phạt vi phạm và bồi thường "
    "thiệt hại, mức phạt do các bên thoả thuận."
)
INSERTED = "8a 11a 11b 12a 25a 44a 86a 89a 112a 119a 120a 131a 133a 136a 191a 191b 198a 198b"


@pytest.fixture(scope="module")
def laws():
    return {a.code: a for a in load_full_laws()}


@pytest.fixture(scope="module")
def index():
    return full_law_index()


def numbers(laws, prefix):
    return [a.article_no for c, a in laws.items() if c.startswith(prefix + "-")]


# ------------------------------------------------------------------ dữ liệu
@pytest.mark.parametrize(
    ("prefix", "last", "repealed"),
    [("LTM2005", 324, 23), ("BLDS2015", 689, 0), ("BLLD2019", 220, 0), ("SHTT2005", 222, 15)],
)
def test_every_article_is_present_in_order(laws, prefix, last, repealed):
    nums = numbers(laws, prefix)
    assert [int(n) for n in nums if n.isdigit()] == list(range(1, last + 1))
    assert len(set(nums)) == len(nums)
    gone = [a for c, a in laws.items() if c.startswith(prefix) and a.status == "EXPIRED"]
    assert len(gone) == repealed
    assert all(a.effective_to < TODAY and "bãi bỏ" in a.note for a in gone)


def test_inserted_articles_follow_their_base_article(laws):
    nums = numbers(laws, "SHTT2005")
    extra = [n for n in nums if not n.isdigit()]
    assert extra == INSERTED.split()
    for n in extra:
        assert int(re.match(r"\d+", nums[nums.index(n) - 1])[0]) == int(re.match(r"\d+", n)[0])
    for prefix in ("LTM2005", "BLDS2015", "BLLD2019"):
        assert all(n.isdigit() for n in numbers(laws, prefix))


def test_articles_are_clean_text(laws):
    assert len(laws) == 1473
    for a in laws.values():
        assert a.title.strip() and a.text.strip(), a.code
        assert a.checked_on and a.effective_from and a.source_url.startswith("https://"), a.code
        both = f"{a.title}\n{a.text}"
        assert not re.search(r"\[\d+\]|⟦|CÔNG BÁO/Số|\(Xem tiếp|\xa0|  ", both), a.code
        assert not re.search(r"^(Chương|Mục|Phần) [IVXLC\d]+\b", a.text, re.M), a.code


def test_known_provisions(laws):
    assert "không quá 8% giá trị phần nghĩa vụ hợp đồng bị vi phạm" in laws["LTM2005-301"].text
    assert "Mức phạt vi phạm do các bên thoả thuận" in laws["BLDS2015-418"].text
    assert "20%/năm" in laws["BLDS2015-468"].text
    assert "Không phải là hiểu biết thông thường" in laws["SHTT2005-84"].text
    assert "đã được đăng ký tại cơ quan quản lý nhà nước" in laws["SHTT2005-148"].text
    assert "Không quá 60 ngày" in laws["BLLD2019-25"].text
    assert "Ít nhất 45 ngày" in laws["BLLD2019-36"].text


def test_curated_articles_equal_full_text(laws):
    curated = load_default_laws()
    assert len(curated) == 24
    for a in curated:
        full = laws[a.code]
        assert a.model_dump(exclude={"contract_types"}) == full.model_dump(
            exclude={"contract_types"}
        )
        assert a.text == full.text


def test_pending_changes_keep_todays_text(laws):
    assert laws["LTM2005-301"].effective_to == date(2027, 12, 31)
    assert laws["BLLD2019-215"].effective_to == date(2027, 2, 28)
    for code, day in (("SHTT2005-148", date(2027, 3, 1)), ("BLLD2019-21", date(2027, 3, 1))):
        a = laws[code]
        assert a.amended_from == day and a.in_force_on(day)
        assert "01/03/2027" in a.note and "/2026/QH16" in a.note
    for a in laws.values():
        if a.amended_from:
            assert a.amended_from > TODAY and a.status != "EXPIRED"


# ------------------------------------------------------------------ hiệu lực theo ngày
def test_amended_warning_starts_on_the_day(laws):
    a = laws["SHTT2005-138"]
    day = date(2027, 3, 1)
    assert "CẢNH BÁO" not in a.context_text() and "CẢNH BÁO" not in a.context_text(TODAY)
    assert "CẢNH BÁO: điều này đã được sửa đổi từ 01/03/2027" in a.context_text(day)
    assert "Sẽ được sửa đổi" in a.validity_text(TODAY)
    assert "Đã được sửa đổi" in a.validity_text(day)
    curated = [x.model_copy(update={"id": i}) for i, x in enumerate(load_default_laws(), 1)]
    for on, warned in ((TODAY, False), (day, True)):
        items = {i.ref_id: i.text for i in knowledge_items([], curated, "SERVICE", on=on)}
        assert ("CẢNH BÁO" in items["law:SHTT2005-138"]) is warned


def test_database_keeps_amended_from(storage):
    assert {a.code for a in storage.laws.list() if a.amended_from} == {
        a.code for a in load_default_laws() if a.amended_from
    }


def test_search_never_returns_expired_and_respects_type_and_day(index):
    gone = [a for a in index.articles if a.status == "EXPIRED"]
    for a in gone:  # hỏi đúng tiêu đề của điều đã bãi bỏ
        hits = index.search(a.title, k=50, by_title=True)
        assert all(h.article.status != "EXPIRED" for h in hits)
    assert index.search(gone[0].title, k=50, include_expired=True)
    labor = {h.article.code for h in index.search("phạt vi phạm hợp đồng", contract_type="LABOR")}
    assert labor and not any(c.startswith("LTM2005") for c in labor)
    q = "mức phạt vi phạm"
    before = [h.article.code for h in index.search(q, on=date(2027, 12, 31), by_title=True)]
    after = [h.article.code for h in index.search(q, on=date(2028, 1, 1), by_title=True)]
    assert before[0] == "LTM2005-301" and "LTM2005-301" not in after


def test_search_prefers_matching_title_for_short_questions(index):
    top = index.search("bồi thường thiệt hại", contract_type="SERVICE", by_title=True)
    assert top[0].article.code == "LTM2005-302"


# ------------------------------------------------------------------ chỗ dành cho điều bổ sung
def rule(i):
    return KnowledgeItem("PLAYBOOK_RULE", i, f"rule:{i}", f"quy tắc {i}")


def law(code):
    a = full_law_index().by_code[code]
    return KnowledgeItem("LAW_ARTICLE", 1, a.ref_id, a.context_text())


def extend(selected, query=PENALTY, slots=2, ctype="SERVICE", on=TODAY, index=None):
    return with_extra_laws(selected, query, contract_type=ctype, on=on, slots=slots, index=index)


def test_zero_slots_is_exactly_the_old_context(monkeypatch):
    monkeypatch.setattr(law_search, "full_law_index", lambda: pytest.fail("không được nạp"))
    items = [rule(1), law_item := KnowledgeItem("LAW_ARTICLE", 2, "law:X", "điều X")]
    assert extend(items, slots=0) == [i.to_context() for i in items]
    assert law_item.to_context() in extend(items, slots=0)


def test_rules_are_never_dropped():
    rules = [rule(i) for i in range(MAX_CONTEXT_ITEMS)]
    assert [c.ref_id for c in extend(rules)] == [r.ref_id for r in rules]
    mixed = [rule(1), law("SHTT2005-46"), rule(2), rule(3), law("SHTT2005-48"), rule(4)]
    out = [c.ref_id for c in extend(mixed)]
    assert len(out) == MAX_CONTEXT_ITEMS and len(set(out)) == len(out)
    assert out[:4] == ["rule:1", "rule:2", "rule:3", "rule:4"]
    assert "law:LTM2005-301" in out[4:]  # hai điều không liên quan nhường chỗ


def test_lowest_ranked_law_is_dropped_first_and_only_for_a_better_one():
    base = [rule(1), rule(2), rule(3), law("LTM2005-301"), law("SHTT2005-46"), law("SHTT2005-48")]
    one = [c.ref_id for c in extend(base, slots=1)]
    assert "law:SHTT2005-46" in one and "law:SHTT2005-48" not in one
    # điều xếp cuối khớp hơn mọi điều còn lại thì không bị thay
    strong = [*(rule(i) for i in range(4)), law("BLDS2015-418"), law("LTM2005-301")]
    assert [c.ref_id for c in extend(strong)] == [i.ref_id for i in strong]


def test_irrelevant_clause_gets_no_extra(index):
    text = "Điều 11. Điều khoản chung\nHợp đồng lập thành 04 bản, mỗi bên giữ 02 bản."
    base = [rule(1), law("SHTT2005-46")]
    hits = index.search(text, contract_type="SERVICE", on=TODAY)
    assert hits and all(h.match < EXTRA_LAW_MIN_MATCH for h in hits)
    assert len(extend(base, text)) == 2


def test_extras_respect_type_day_and_length():
    ids = {c.ref_id for c in extend([rule(1)], ctype="LABOR")}
    assert not any(i.startswith("law:LTM") for i in ids)
    late = {c.ref_id for c in extend([rule(1)], on=date(2028, 1, 1))}
    assert not {"law:LTM2005-300", "law:LTM2005-301", "law:LTM2005-307"} & late
    for c in extend([rule(1)], "Chấm dứt hợp đồng lao động\nđơn phương chấm dứt", ctype="LABOR"):
        assert len(c.text) <= EXTRA_LAW_CHARS


def test_expired_article_is_never_an_extra():
    gone = LawArticle(
        code="A-1", law_name="Luật A", article_no="1", title="Phạt vi phạm", text=PENALTY,
        status="EXPIRED",
    )  # fmt: skip
    live = gone.model_copy(update={"code": "A-2", "article_no": "2", "status": "IN_FORCE"})
    out = extend([rule(1)], index=LawIndex([gone, live]))
    assert [c.ref_id for c in out] == ["rule:1", "law:A-2"]


def test_pipeline_adds_extra_laws_only_when_asked():
    paras, clauses = load("hd_dich_vu")
    playbooks = load_default_playbooks()
    for i, r in enumerate((r for p in playbooks for r in p.rules), 1):
        r.id = i
    curated = [a.model_copy(update={"id": i}) for i, a in enumerate(load_default_laws(), 1)]
    meta = ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A")

    def contexts(**kw):
        host = FakeHostClient()
        pipe = ReviewPipeline(host, playbooks, curated, **kw)
        asyncio.run(pipe.run(PipelineInput(paras, clauses, meta=meta, our_party="A")))
        return {r.clause.clause_id: r.context for r in host.calls if r.task == "AUDIT_CLAUSE"}

    off, on = contexts(), contexts(extra_laws=2)
    assert ToolContext.extra_laws == 0  # rà soát lại trong hỏi đáp dùng cùng mặc định
    _pb, rules = select_playbook(prompt_rules(playbooks), "SERVICE")
    old = Retriever(knowledge_items(rules, curated, "SERVICE", on=date.today()))
    codes = {a.ref_id for a in curated}
    for c in clauses:
        if c.clause_id not in off:
            continue
        before = [i.to_context() for i in old.search(f"{c.title}\n{c.text}")]
        assert off[c.clause_id] == before
        rules_before = [i.ref_id for i in before if i.kind == "PLAYBOOK_RULE"]
        rules_after = [i.ref_id for i in on[c.clause_id] if i.kind == "PLAYBOOK_RULE"]
        assert rules_after == rules_before and len(on[c.clause_id]) <= MAX_CONTEXT_ITEMS
    assert any(
        i.ref_id not in codes for ctx in on.values() for i in ctx if i.kind != "PLAYBOOK_RULE"
    )


# ------------------------------------------------------------------ rút gọn
def test_trim_keeps_whole_clauses_and_marks_gaps(laws):
    for a in laws.values():
        short = trim_law_text(a.text, "chấm dứt hợp đồng, bồi thường thiệt hại", 900)
        if len(a.text) <= 900:
            assert short == a.text
            continue
        assert GAP in short.split("\n"), a.code
        assert f"{GAP}\n{GAP}" not in short, a.code
        lines = a.text.split("\n")
        kept = [x for x in short.split("\n") if x != GAP]
        it = iter(lines)
        assert kept and all(x in it for x in kept), a.code  # trọn dòng, đúng thứ tự gốc
        assert len(short) <= 1100, (a.code, len(short))


def test_trim_keeps_the_best_matching_clause():
    text = "\n".join(f"{i}. Nội dung chung số {i} " + "về việc khác " * 12 for i in range(1, 9))
    text += "\n9. Bên vi phạm phải bồi thường tổn thất thực tế."
    out = trim_law_text(text, "bồi thường tổn thất", 400)
    assert out.endswith("9. Bên vi phạm phải bồi thường tổn thất thực tế.") and GAP in out
    for part in out.split("\n"):
        assert part == GAP or part in text.split("\n")


# ------------------------------------------------------------------ tra theo số điều
@pytest.mark.parametrize(
    ("query", "codes"),
    [
        ("Điều 301 Luật Thương mại", ["LTM2005-301"]),
        ("Điều 144 SHTT", ["SHTT2005-144"]),
        ("dieu 144 luat so huu tri tue", ["SHTT2005-144"]),
        ("khoản 2 Điều 468 Bộ luật Dân sự 2015", ["BLDS2015-468"]),
        ("Điều 301 và Điều 302 Luật Thương mại", ["LTM2005-301", "LTM2005-302"]),
        ("Luật Thương mại Điều 301 và BLDS Điều 418", ["LTM2005-301", "BLDS2015-418"]),
        ("Điều 418 BLDS, Điều 301 LTM", ["BLDS2015-418", "LTM2005-301"]),
        ("Điều 86a Luật Sở hữu trí tuệ", ["SHTT2005-86a"]),
        ("LTM2005-301", ["LTM2005-301"]),
        ("Điều 301", ["LTM2005-301", "BLDS2015-301"]),
        ("Điều 5 của hợp đồng quy định thanh toán thế nào", []),
        ("Điều 10 Luật Doanh nghiệp", []),
        ("mức phạt vi phạm tối đa", []),
    ],
)
def test_article_named_in_question(index, query, codes):
    found, unknown = index.mentioned(query)
    assert [a.code for a in found] == codes and unknown == []


def lookup(query, contract_type="SERVICE", signed_on=TODAY):
    meta = ContractMeta(
        contract_type=contract_type, is_commercial=True, our_party="A", signed_on=signed_on
    )
    box = ToolBox(ToolContext([], [], meta, lambda: [], load_default_playbooks(), []))
    raw = asyncio.run(box.run(ToolCall(name="lookup_law", arguments={"query": query})))
    assert len(raw) <= TOOL_RESULT_CHARS < MAX_MESSAGE_CHARS
    data = json.loads(raw)
    assert "truncated" not in data and "error" not in data
    return data


def test_lookup_law_by_number_returns_exact_article(laws):
    data = lookup("Điều 301 Luật Thương mại")
    assert [r["ref_id"] for r in data["results"]] == ["law:LTM2005-301"]
    r = data["results"][0]
    assert laws["LTM2005-301"].text in r["text"]
    assert "đến hết 31/12/2027" in r["validity"] and "27/2026/QH16" in r["note"]
    # nêu đích danh thì vẫn trả dù không hợp loại hợp đồng hoặc đã hết hiệu lực, nhưng nói rõ
    late = lookup("Điều 301 Luật Thương mại", "LABOR", date(2028, 3, 1))["results"][0]
    assert late["validity"].startswith("KHÔNG áp dụng")
    gone = lookup("Điều 103 Luật Thương mại")["results"][0]
    assert gone["validity"].startswith("ĐÃ BỊ BÃI BỎ từ 01/01/2026")
    assert lookup("Điều 999 Luật Thương mại")["not_found"] == ["LTM2005-999"]


def test_lookup_law_long_articles_stay_valid_json():
    one = lookup("Điều 4 Luật Sở hữu trí tuệ")["results"]
    assert len(one) == 1 and len(one[0]["text"]) > 3000 and GAP in one[0]["text"]
    many = lookup("Điều 4, 56, 74, 95, 165 Luật Sở hữu trí tuệ")
    assert len(many["results"]) == 4 and many["more"] == ["law:SHTT2005-165"]


def test_lookup_law_searches_beyond_curated_articles():
    ids = [r["ref_id"] for r in lookup("giải quyết tranh chấp thương mại")["results"]]
    assert "law:LTM2005-317" in ids
    assert ids and "law:LTM2005-317" not in [
        r["ref_id"]
        for r in lookup("giải quyết tranh chấp thương mại", signed_on=date(2028, 1, 1))["results"]
    ]


def test_context_text_of_trimmed_article_keeps_heading(laws):
    text = law_context_text(laws["SHTT2005-148"], "đăng ký", date(2027, 3, 1), 600)
    assert text.startswith("Điều 148 Luật Sở hữu trí tuệ 2005") and "CẢNH BÁO" in text
