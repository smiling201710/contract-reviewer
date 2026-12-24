from datetime import date

import pytest
from cr_client.knowledge import PlaybookRule, load_default_playbooks, select_playbook
from cr_client.rules import NumberWordsError, RuleEngine, parse_vn_number, words_to_number
from cr_client.services.playbook_service import PlaybookError, validate_rule
from cr_shared.schemas import ContractMeta

from tests.conftest import doc_from_texts, load


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("Một tỷ hai trăm triệu đồng", 1_200_000_000),
        ("Một tỷ không trăm năm mươi triệu đồng", 1_050_000_000),
        ("hai mươi triệu đồng chẵn", 20_000_000),
        ("Mười lăm nghìn đồng", 15_000),
        ("một trăm linh năm", 105),
        ("hai mươi mốt", 21),
        ("ba mươi tư triệu năm trăm nghìn", 34_500_000),
        ("Một nghìn tỷ đồng", 1_000_000_000_000),
        ("bảy trăm lẻ năm triệu không trăm mười hai nghìn", 705_012_000),
        ("Bằng chữ: năm mươi lăm triệu đồng", 55_000_000),
    ],
)
def test_words_to_number(text, value):
    assert words_to_number(text) == value


def test_words_to_number_rejects_non_numbers():
    with pytest.raises(NumberWordsError):
        words_to_number("đã bao gồm thuế VAT")
    with pytest.raises(NumberWordsError):
        words_to_number("")


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1.200.000.000", 1.2e9),
        ("0,05", 0.05),
        ("12", 12),
        ("8.5", 8.5),
        ("1.500.000,5", 1500000.5),
    ],
)
def test_parse_vn_number(text, value):
    assert parse_vn_number(text) == value


def ids(rules):
    for i, r in enumerate(rules, start=1):
        r.id = i
    return rules


def default_rules(ctype):
    pbs = load_default_playbooks()
    n = 0
    for pb in pbs:
        for r in pb.rules:
            n += 1
            r.id = n
    return select_playbook(pbs, ctype)


EXPECTED = {
    "hd_dich_vu": (
        "SERVICE",
        True,
        {"PENALTY", "AUTO_RENEWAL", "TERMINATION", "LIABILITY", "PAYMENT"},
        {"FORCE_MAJEURE", "DISPUTE"},
    ),
    "hd_mua_ban": ("SALE", True, {"PENALTY", "PAYMENT"}, {"WARRANTY"}),
    "hd_lao_dong": (
        "LABOR",
        False,
        {"TERMINATION", "PROBATION", "PROBATION_SALARY"},
        {"SOCIAL_INSURANCE"},
    ),
}


SIGNED = date(2026, 12, 1)  # ngày ký cố định: kết quả không đổi theo ngày chạy test


@pytest.mark.parametrize("name", EXPECTED)
def test_default_playbooks_on_fixtures(name):
    ctype, commercial, categories, missing = EXPECTED[name]
    paras, clauses = load(name)
    _, rules = default_rules(ctype)
    meta = ContractMeta(
        contract_type=ctype, is_commercial=commercial, our_party="A", signed_on=SIGNED
    )
    res = RuleEngine(rules).run(paras, clauses, meta)
    assert {f.category for f in res.findings} == categories
    assert {m.category for m in res.missing} == missing
    by_id = {p.paragraph_id: p for p in paras}
    for f in res.findings:  # mọi phát hiện của luật cứng có Span đúng nguyên văn
        assert by_id[f.span.paragraph_id].text[f.span.start : f.span.end] == f.exact_quote
        assert f.source == "RULE" and f.match_score == 100 and f.rule_id is not None
        assert f.exact_quote == f.exact_quote.strip()
    assert len({f.finding_id for f in res.findings}) == len(res.findings)


def test_payment_rule_reads_table_cell_and_respects_scope():
    paras, clauses = load("hd_dich_vu")
    _, rules = default_rules("SERVICE")
    res = RuleEngine([r for r in rules if r.category == "PAYMENT"]).run(
        paras, clauses, ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A")
    )
    assert sorted(f.span.paragraph_id for f in res.findings) == ["p0017", "t00r02c02p00"]


def test_penalty_rule_only_for_commercial_contracts():
    paras, clauses = load("hd_dich_vu")
    _, rules = default_rules("SERVICE")
    civil = ContractMeta(contract_type="SERVICE", is_commercial=False, our_party="A")
    assert "PENALTY" not in {
        f.category for f in RuleEngine(rules).run(paras, clauses, civil).findings
    }


# ------------------------------------------------ các loại kiểm tra trên văn bản tự dựng
def run(texts, rule, meta=None):
    paras, clauses = doc_from_texts(texts)
    meta = meta or ContractMeta(contract_type="OTHER", is_commercial=True, our_party="A")
    return RuleEngine(ids([rule])).run(paras, clauses, meta)


def rule(check, **params):
    return PlaybookRule(
        category=check.upper(),
        rule_title=check,
        standard_position="x",
        check_type="RULE",
        params={"check": check, **params},
    )


def test_amount_words_mismatch():
    texts = [
        "HỢP ĐỒNG",
        "Điều 1. Giá",
        "Giá trị là 1.250.000.000 đồng (Một tỷ hai trăm triệu đồng).",
        "Phí 5.000.000 VNĐ (năm triệu đồng)",
        "Thuế 10.000 đồng (đã gồm VAT)",
    ]
    res = run(texts, rule("amount_words"))
    assert len(res.findings) == 1
    f = res.findings[0]
    assert f.exact_quote.startswith("1.250.000.000 đồng (Một tỷ")
    assert "1.250.000.000" in f.explanation and "1.200.000.000" in f.explanation


def test_cross_reference():
    texts = [
        "HỢP ĐỒNG",
        "Điều 1. Phạm vi",
        "Theo Điều 2 và Điều 7 của hợp đồng này.",
        "Áp dụng Điều 301 Luật Thương mại 2005.",
        "Điều 2. Giá",
        "Xem Điều 1.",
    ]
    res = run(texts, rule("cross_reference"))
    assert [f.exact_quote for f in res.findings] == ["Điều 7"]
    assert "Điều 1–2" in res.findings[0].explanation


def test_party_names():
    texts = [
        "HỢP ĐỒNG",
        "BÊN A (Bên mua): CÔNG TY TNHH HOA SEN XANH",
        "BÊN B: CÔNG TY CỔ PHẦN SAO MAI",
        "Điều 1. Thanh toán",
        "Công ty TNHH Hoa Sen Xanh thanh toán cho Công ty Cổ phần Sao Mai.",
        "Điều 2. Bảo hành",
        "Công ty TNHH Ánh Trăng bảo hành sản phẩm.",
    ]
    res = run(texts, rule("party_names", min_similarity=85))
    assert [f.exact_quote for f in res.findings] == ["Công ty TNHH Ánh Trăng"]


def test_party_names_on_own_line_as_in_official_templates():
    """Mẫu của Bộ Nội vụ: “BÊN B: BÊN CUNG ỨNG DỊCH VỤ” rồi “Tên doanh nghiệp: …” ở dòng dưới."""
    texts = [
        "HỢP ĐỒNG DỊCH VỤ",
        "BÊN A: BÊN SỬ DỤNG DỊCH VỤ",
        "Cơ quan, đơn vị: Trung tâm Lưu trữ Mẫu",
        "BÊN B: BÊN CUNG ỨNG DỊCH VỤ",
        "Tên doanh nghiệp: Công ty TNHH Sao Mai",
        "Điều 1. Nội dung",
        "Công ty TNHH Sao Mai cung cấp dịch vụ.",
        "Điều 2. Giám sát",
        "Công ty TNHH Ánh Trăng giám sát việc thực hiện.",
    ]
    res = run(texts, rule("party_names", min_similarity=85))
    assert [f.exact_quote for f in res.findings] == ["Công ty TNHH Ánh Trăng"]


@pytest.mark.parametrize("ctype", ["SERVICE", "LABOR"])
def test_termination_described_as_breach_is_not_a_right(ctype):
    """“Đơn phương chấm dứt hợp đồng trái quy định” (mẫu 05/2023/TT-BNV) mô tả một vi phạm."""
    paras, clauses = doc_from_texts(
        [
            "HỢP ĐỒNG",
            "Điều 4. Vi phạm hợp đồng",
            "Bên B bị coi là vi phạm hợp đồng khi: c) Đơn phương chấm dứt hợp đồng trái quy định.",
            "Điều 5. Chấm dứt",
            "Bên A có quyền đơn phương chấm dứt hợp đồng mà không cần báo trước.",
        ]
    )
    meta = ContractMeta(contract_type=ctype, is_commercial=ctype != "LABOR", our_party="A")
    found = [
        f.exact_quote
        for f in RuleEngine(default_rules(ctype)[1]).run(paras, clauses, meta).findings
        if f.category == "TERMINATION"
    ]
    assert found == ["đơn phương chấm dứt hợp đồng mà không cần báo trước"]


def test_number_limit_min_max_and_keywords():
    texts = [
        "HỢP ĐỒNG",
        "Điều 1. Lao động",
        "Làm việc 52 giờ/tuần.",
        "Làm việc 40 giờ / tuần.",
        "Lương thử việc bằng 90% lương chính thức.",
    ]
    hours = rule("number_limit", pattern=r"(\d+)\s*giờ\s*/\s*tuần", max=48)
    assert [f.exact_quote for f in run(texts, hours).findings] == ["52 giờ/tuần"]
    salary = rule("number_limit", pattern=r"lương thử việc[^.]{0,30}?(\d+)\s*%", min=85)
    assert run(texts, salary).findings == []
    kw = rule("keywords", patterns=[r"giờ\s*/\s*tuần"])
    assert len(run(texts, kw).findings) == 2


def test_required_and_disabled_and_bad_check():
    texts = ["HỢP ĐỒNG", "Điều 1. Giá", "Giá cố định."]
    req = rule("required", keywords=["bất khả kháng"])
    res = run(texts, req)
    assert [m.category for m in res.missing] == ["REQUIRED"]
    assert (
        run(
            [*texts, "Điều 2. Bất khả kháng", "Thiên tai."],
            rule("required", keywords=["bất khả kháng"]),
        ).missing
        == []
    )
    off = rule("required", keywords=["x"])
    off.enabled = False
    assert run(texts, off).missing == []
    with pytest.raises(ValueError, match="check không hợp lệ"):
        run(texts, rule("unknown"))


# ------------------------------------------------ cách viết thường gặp (Playbook mặc định)
# (loại hợp đồng, câu, nhóm phải báo hoặc None nếu câu đó ổn)
WORDINGS = [
    ("SERVICE", "Bên B chịu phạt 12% giá trị", "PENALTY"),
    ("SERVICE", "Mức phạt vi phạm là 12%.", "PENALTY"),
    ("SERVICE", "phạt vi phạm hợp đồng với mức 20%", "PENALTY"),
    ("SERVICE", "phạt 12 (mười hai) % giá trị", "PENALTY"),
    ("SERVICE", "phạt vi phạm và bồi thường 100% thiệt hại", None),
    ("SERVICE", "phạt chậm trả 20%/năm", None),
    ("SERVICE", "Mức phạt tối đa 8%", None),
    ("SERVICE", "Bên A thanh toán trong vòng 60 (sáu mươi) ngày", "PAYMENT"),
    ("SERVICE", "thanh toán trong thời hạn 02 tháng", "PAYMENT"),
    ("SERVICE", "Thời hạn thanh toán: 45 ngày", "PAYMENT"),
    ("SERVICE", "Bên A thanh toán trong vòng 30 ngày", None),
    ("SERVICE", "tự động được gia hạn thêm 12 (mười hai) tháng", "AUTO_RENEWAL"),
    ("SERVICE", "Hợp đồng không tự động gia hạn", None),
    (
        "SERVICE",
        "Mỗi bên có quyền đơn phương chấm dứt hợp đồng nếu thông báo bằng văn bản trước 30 ngày",
        None,
    ),
    ("SERVICE", "Mỗi bên được đơn phương chấm dứt hợp đồng mà không cần báo trước", "TERMINATION"),
    ("SERVICE", "Bên B đơn phương chấm dứt hợp đồng, báo trước 5 ngày", "TERMINATION"),
    ("SERVICE", "Bên B không chịu trách nhiệm trong trường hợp bất khả kháng", None),
    ("SERVICE", "Bên B không chịu trách nhiệm về dữ liệu", "LIABILITY"),
    ("SERVICE", "Quyền sở hữu trí tuệ đối với sản phẩm thuộc về Bên B", "INTELLECTUAL_PROPERTY"),
    (
        "SERVICE",
        "Toàn bộ quyền tác giả đối với phần mềm thuộc sở hữu của Bên B",
        "INTELLECTUAL_PROPERTY",
    ),
    ("SERVICE", "Quyền sở hữu trí tuệ có sẵn của Bên B thuộc về Bên B", None),
    (
        "SERVICE",
        "Tác giả chuyển nhượng toàn bộ quyền tài sản và quyền nhân thân cho Bên A",
        "INTELLECTUAL_PROPERTY",
    ),
    ("SERVICE", "Tác giả không chuyển nhượng quyền nhân thân", None),
    ("SERVICE", "Bên B chuyển giao toàn bộ quyền tài sản, trừ quyền nhân thân", None),
    ("LABOR", "Thời gian thử việc: 03 tháng", "PROBATION"),
    ("LABOR", "Thử việc 90 (chín mươi) ngày", "PROBATION"),
    ("LABOR", "03 tháng thử việc", "PROBATION"),
    ("LABOR", "Thời gian thử việc là 02 tháng", None),
    ("LABOR", "Sau thử việc ký hợp đồng 12 tháng", None),
    ("LABOR", "làm việc 54 giờ một tuần", "WORKING_HOURS"),
    ("LABOR", "54 giờ trong 01 tuần", "WORKING_HOURS"),
    ("LABOR", "Mỗi tuần làm việc 54 giờ", "WORKING_HOURS"),
    ("LABOR", "48 giờ/tuần, làm thêm 200 giờ/năm", None),
    ("LABOR", "Tuần làm 06 ngày, 08 giờ/ngày", None),
    ("LABOR", "Lương trong thời gian thử việc bằng 80%", "PROBATION_SALARY"),
    ("LABOR", "Thử việc hưởng 70% lương", "PROBATION_SALARY"),
    ("LABOR", "Lương thử việc bằng 85%", None),
    ("LABOR", "Công ty đơn phương chấm dứt hợp đồng lao động", "TERMINATION"),
    (
        "LABOR",
        "đơn phương chấm dứt hợp đồng lao động theo quy định của pháp luật và báo trước 30 ngày",
        None,
    ),
    ("NDA", "Bên nhận giữ bí mật thông tin trong thời hạn 06 tháng", "CONFIDENTIALITY"),
    ("NDA", "Nghĩa vụ bảo mật có hiệu lực 01 năm kể từ ngày chấm dứt", "CONFIDENTIALITY"),
    ("NDA", "Nghĩa vụ bảo mật kéo dài 03 năm", None),
    ("NDA", "Thỏa thuận bảo mật có thời hạn 12 tháng", None),
]


@pytest.mark.parametrize(("ctype", "sentence", "category"), WORDINGS)
def test_default_rules_on_common_wordings(ctype, sentence, category):
    paras, clauses = doc_from_texts(["HỢP ĐỒNG", "Điều 1. Nội dung", sentence])
    meta = ContractMeta(
        contract_type=ctype, is_commercial=ctype != "LABOR", our_party="A", signed_on=SIGNED
    )
    res = RuleEngine(default_rules(ctype)[1]).run(paras, clauses, meta)
    assert [f.category for f in res.findings] == ([category] if category else [])


def test_default_rules_are_valid():
    for pb in load_default_playbooks():
        for r in pb.rules:
            validate_rule(r)


def test_number_limit_converts_units_and_reports_original_text():
    r = rule(
        "number_limit",
        patterns=[r"(?P<value>\d+) (?P<unit>ngày|tháng) thử việc"],
        unit_factors={"ngày": 1, "tháng": 30},
        max=60,
        unit=" ngày",
    )
    res = run(["HỢP ĐỒNG", "Điều 1. A", "02 tháng thử việc; 03 tháng thử việc."], r)
    assert [f.exact_quote for f in res.findings] == ["03 tháng thử việc"]
    assert "03 tháng (khoảng 90 ngày)" in res.findings[0].explanation
    del r.params["unit_factors"]
    with pytest.raises(PlaybookError, match="unit_factors"):
        validate_rule(r)


def test_nda_playbook_reports_missing_clauses():
    texts = ["THỎA THUẬN BẢO MẬT", "Điều 1. Nội dung", "Bên B giữ kín tài liệu của Bên A."]
    paras, clauses = doc_from_texts(texts)
    meta = ContractMeta(contract_type="NDA", is_commercial=True, our_party="A", signed_on=SIGNED)
    res = RuleEngine(default_rules("NDA")[1]).run(paras, clauses, meta)
    assert {m.category for m in res.missing} == {
        "CONFIDENTIALITY_SCOPE",
        "CONFIDENTIALITY_EXCEPTION",
        "CONFIDENTIALITY_RETURN",
        "BREACH_REMEDY",
        "DISPUTE",
    }
