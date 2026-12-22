"""Hiệu lực theo ngày giao kết: dữ liệu điều luật, nhận diện ngày ký, rule engine, RAG."""

import json
from datetime import date
from importlib.resources import files

import pytest
from cr_client.ai_agent.rag import knowledge_items
from cr_client.knowledge import LawArticle, law_date, load_default_laws
from cr_client.rules import RuleEngine, detect_signed_on
from cr_client.services.playbook_service import PlaybookError, validate_rule
from cr_shared.schemas import ContractMeta, Paragraph

from tests.conftest import doc_from_texts, load
from tests.unit.test_rules import default_rules, rule, run

REPEAL_DAY = date(2028, 1, 1)  # Luật 27/2026/QH16 bãi bỏ Chương VII Luật Thương mại


def paras(*texts):
    return [Paragraph(paragraph_id=f"p{i:04d}", text=t) for i, t in enumerate(texts)]


# ------------------------------------------------------------------ dữ liệu điều luật đi kèm
def test_bundled_laws_are_verified_official_text():
    raw = json.loads(files("cr_client.assets").joinpath("law_articles.json").read_text("utf-8"))
    assert raw["format"] == "contract-reviewer/law-articles@2"
    assert "TÓM TẮT" not in raw["note"]
    laws = load_default_laws()
    assert len(laws) == 24 and len({a.code for a in laws}) == 24
    for a in laws:
        assert a.status in ("IN_FORCE", "AMENDED"), a.code
        assert a.source_url and a.source_url.startswith("https://phapluat.gov.vn/legal-documents/")
        assert a.checked_on is not None and a.effective_from is not None
        assert not a.text.startswith("Điều "), a.code  # chỉ thân điều, không lẫn tiêu đề
    by_code = {a.code: a for a in laws}
    # nguyên văn chứa đúng ngưỡng mà Playbook dùng
    assert "không quá 8% giá trị phần nghĩa vụ hợp đồng bị vi phạm" in by_code["LTM2005-301"].text
    assert "ít nhất phải bằng 85% mức lương" in by_code["BLLD2019-26"].text
    assert "Không quá 60 ngày" in by_code["BLLD2019-25"].text
    assert "không quá 48 giờ trong 01 tuần" in by_code["BLLD2019-105"].text
    assert "bí mật kinh doanh" in by_code["SHTT2005-127"].text
    assert "quyền nhân thân" in by_code["SHTT2005-45"].text
    assert all("160/2026/VBHN" in a.note for a in laws if a.code.startswith("SHTT2005-"))
    # chế tài thương mại: chỉ cho hợp đồng giao kết trước 01/01/2028, có ghi văn bản bãi bỏ
    for a in laws:
        if a.code.startswith("LTM2005-"):
            assert a.effective_to == date(2027, 12, 31)
            assert "27/2026/QH16" in a.note
        else:
            assert a.effective_to is None


def test_in_force_on_window():
    a = LawArticle(
        code="X-1",
        law_name="Luật X",
        article_no="1",
        title="t",
        text="nội dung",
        effective_from=date(2006, 1, 1),
        effective_to=date(2027, 12, 31),
        status="IN_FORCE",
    )
    assert a.in_force_on(date(2027, 12, 31))
    assert not a.in_force_on(REPEAL_DAY)
    assert not a.in_force_on(date(2005, 12, 31))
    assert not a.model_copy(update={"status": "EXPIRED"}).in_force_on(date(2020, 1, 1))
    assert "đến hết 31/12/2027" in a.context_text()


def test_law_date_prefers_signing_date():
    meta = ContractMeta(contract_type="SALE", is_commercial=True, our_party="A")
    assert law_date(meta, today=date(2026, 12, 20)) == date(2026, 12, 20)
    signed = meta.model_copy(update={"signed_on": date(2025, 3, 1)})
    assert law_date(signed, today=date(2030, 1, 1)) == date(2025, 3, 1)
    assert law_date(None, today=date(2026, 1, 2)) == date(2026, 1, 2)


# ------------------------------------------------------------------ nhận diện ngày giao kết
@pytest.mark.parametrize(
    ("texts", "expected"),
    [
        (["HỢP ĐỒNG DỊCH VỤ", "Hôm nay, ngày 01 tháng 12 năm 2026, tại Hà Nội"], date(2026, 12, 1)),
        (["Hà Nội, ngày 5 tháng 3 năm 2027", "HỢP ĐỒNG"], date(2027, 3, 5)),
        (["Hôm nay, ngày 15/01/2028 tại TP. Hồ Chí Minh"], date(2028, 1, 15)),
        # dòng địa danh ngày tháng đứng trước nhưng câu "Hôm nay" mới là ngày ký
        (
            ["Hà Nội, ngày 1 tháng 1 năm 2026", "Hôm nay, ngày 02 tháng 01 năm 2026"],
            date(2026, 1, 2),
        ),
    ],
)
def test_detect_signed_on(texts, expected):
    assert detect_signed_on(paras(*texts)) == expected


def test_detect_signed_on_ignores_other_dates():
    assert (
        detect_signed_on(
            paras(
                "Căn cứ Bộ luật Dân sự số 91/2015/QH13 ngày 24 tháng 11 năm 2015;",
                "- Căn cứ Luật Thương mại ngày 14/6/2005;",
                "Đại diện: ông A, sinh ngày 01/01/1980, CCCD cấp ngày 02/02/2021",
                "Giấy chứng nhận đăng ký doanh nghiệp số 0101 đăng ký ngày 03/03/2015",
                "ngày 31 tháng 2 năm 2026",  # ngày không tồn tại
                "Điều 1. Nội dung",
                "Hôm nay, ngày 09 tháng 09 năm 2026",  # sau Điều 1: không phải phần mở đầu
            )
        )
        is None
    )


def test_fixture_signing_dates():
    p, _ = load("hd_dich_vu")
    assert detect_signed_on(p) == date(2026, 12, 1)
    p, _ = load("hd_lao_dong")
    assert detect_signed_on(p) != date(2000, 1, 1)  # "sinh ngày 01/01/2000" (NFD) không tính


# ------------------------------------------------------------------ rule engine theo ngày
def test_penalty_rule_stops_for_contracts_signed_from_2028():
    paras_, clauses = load("hd_dich_vu")
    _, rules = default_rules("SERVICE")
    meta = ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A")

    def cats(m, today=None):
        return {f.category for f in RuleEngine(rules, today=today).run(paras_, clauses, m).findings}

    assert "PENALTY" in cats(meta.model_copy(update={"signed_on": date(2027, 12, 31)}))
    assert "PENALTY" not in cats(meta.model_copy(update={"signed_on": REPEAL_DAY}))
    # không biết ngày ký: dùng hôm nay
    assert "PENALTY" in cats(meta, today=date(2026, 12, 20))
    assert "PENALTY" not in cats(meta, today=date(2028, 6, 1))


def test_valid_from_and_until_params():
    r = rule("keywords", patterns=["tự động gia hạn"], valid_from="2026-01-01")
    texts = ["Điều 1. Thời hạn", "Hợp đồng tự động gia hạn."]
    old = ContractMeta(
        contract_type="OTHER", is_commercial=True, our_party="A", signed_on=date(2025, 12, 31)
    )
    assert run(texts, r, old).findings == []
    assert len(run(texts, r, old.model_copy(update={"signed_on": date(2026, 1, 1)})).findings) == 1


def test_validate_rule_checks_dates():
    validate_rule(rule("keywords", patterns=["x"], valid_until="2027-12-31"))
    with pytest.raises(PlaybookError, match="YYYY-MM-DD"):
        validate_rule(rule("keywords", patterns=["x"], valid_until="31/12/2027"))
    with pytest.raises(PlaybookError, match="đúng 1 nhóm"):  # lỗi cũ vẫn giữ thông báo riêng
        validate_rule(rule("number_limit", pattern="(a)(b)", max=1))


# ------------------------------------------------------------------ RAG theo ngày
def test_knowledge_items_filter_by_signing_day():
    laws = [a.model_copy(update={"id": i}) for i, a in enumerate(load_default_laws(), start=1)]
    before = {i.ref_id for i in knowledge_items([], laws, "SALE", on=date(2027, 6, 1))}
    after = {i.ref_id for i in knowledge_items([], laws, "SALE", on=REPEAL_DAY)}
    assert "law:LTM2005-301" in before and "law:LTM2005-301" not in after
    assert "law:BLDS2015-418" in before and "law:BLDS2015-418" in after
    assert not any(r.startswith("law:BLLD") for r in before)  # lọc theo loại hợp đồng


def test_doc_from_texts_still_works_without_dates():
    p, c = doc_from_texts(["Điều 1. A", "nội dung"])
    assert detect_signed_on(p) is None and c
