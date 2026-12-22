import pytest
from cr_client.document_engine import parse_docx, segment
from cr_client.document_engine.segmenter import detect_strategy
from cr_shared.schemas import Paragraph

from tests.conftest import CONTRACTS, contract

EXPECTED = {
    # (cách nhận diện, số điều khoản gồm cả phần mở đầu, tiêu đề điều cuối)
    "hd_dich_vu": ("điều", 10, "Điều 9. Điều khoản chung"),
    "hd_mua_ban": ("điều", 8, "ĐIỀU 7: GIẢI QUYẾT TRANH CHẤP"),
    "hd_lao_dong": ("điều", 7, "Điều 6. Điều khoản thi hành"),
}


@pytest.mark.parametrize("name", CONTRACTS)
def test_clause_count_and_titles(name):
    paras = parse_docx(contract(name)).paragraphs
    strategy, count, last_title = EXPECTED[name]
    assert detect_strategy(paras)[0] == strategy
    clauses = segment(paras)
    assert len(clauses) == count
    assert clauses[0].clause_id == "c00" and clauses[0].title == "Phần mở đầu"
    assert clauses[-1].title == last_title
    # mọi đoạn thuộc đúng một điều khoản, theo thứ tự
    flat = [pid for c in clauses for pid in c.paragraph_ids]
    assert flat == [p.paragraph_id for p in paras]


def test_table_belongs_to_open_clause():
    clauses = segment(parse_docx(contract("hd_dich_vu")).paragraphs)
    payment = next(c for c in clauses if c.title == "Điều 3. Thanh toán")
    assert "t00r02c02p00" in payment.paragraph_ids
    assert "Sau khi nghiệm thu, trong vòng 60 ngày" in payment.text


def test_dieu_mentions_inside_sentences_are_not_headings():
    clauses = segment(parse_docx(contract("hd_dich_vu")).paragraphs)
    penalty = next(c for c in clauses if c.title == "Điều 5. Phạt vi phạm")
    assert any(line.startswith("Điều 5 của hợp đồng này") for line in penalty.text.split("\n"))


def P(i, text, numbering=None, style=None):
    return Paragraph(paragraph_id=f"p{i:04d}", text=text, numbering=numbering, style=style)


def test_heading_style_strategy_and_lowercase_guard():
    paras = [
        P(0, "HỢP ĐỒNG"),
        P(1, "Phạm vi", style="Heading 1"),
        P(2, "Điều 3 áp dụng cho bên A."),
        P(3, "Giá", style="heading 1"),
        P(4, "Nội dung."),
    ]
    assert detect_strategy(paras)[0] == "heading"  # "Điều 3 áp dụng" không phải tiêu đề
    assert [c.title for c in segment(paras)] == ["Phần mở đầu", "Phạm vi", "Giá"]


def test_numbered_title_strategy():
    paras = [
        P(0, "ĐỐI TƯỢNG", numbering="1."),
        P(1, "Bên A thuê Bên B.", numbering="a)"),
        P(2, "GIÁ TRỊ", numbering="2."),
        P(3, "Giá là 10 triệu đồng."),
        P(4, "Bên A phải trả tiền đúng hạn.", numbering="3."),  # câu dài kết thúc bằng dấu chấm
    ]
    assert detect_strategy(paras)[0] == "số"
    assert [c.title for c in segment(paras)] == ["1. ĐỐI TƯỢNG", "2. GIÁ TRỊ"]


def test_no_structure_and_long_clause_split():
    paras = [P(i, f"Câu số {i} " + "x" * 50) for i in range(10)]
    assert detect_strategy(paras) is None
    whole = segment(paras)
    assert len(whole) == 1 and whole[0].title == "Toàn văn"
    parts = segment(paras, max_chars=200)
    assert len(parts) > 1
    assert [pid for c in parts for pid in c.paragraph_ids] == [p.paragraph_id for p in paras]
    assert parts[0].clause_id == "c01-1" and "(phần 1/" in parts[0].title
    assert segment([]) == []
