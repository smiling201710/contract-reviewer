import unicodedata
import zipfile

import docx
import pytest
from cr_client.document_engine import DocumentLoadError, parse_docx
from cr_shared.schemas import PARAGRAPH_ID_RE
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from tests.conftest import CONTRACTS, contract

EXPECTED_PARAGRAPHS = {"hd_dich_vu": 41, "hd_mua_ban": 37, "hd_lao_dong": 27}


@pytest.mark.parametrize("name", CONTRACTS)
def test_fixture_parses(name):
    doc = parse_docx(contract(name))
    assert len(doc.paragraphs) == EXPECTED_PARAGRAPHS[name]
    assert doc.warnings == []
    assert len(doc.file_hash) == 64
    ids = [p.paragraph_id for p in doc.paragraphs]
    assert len(ids) == len(set(ids))
    assert all(PARAGRAPH_ID_RE.match(i) for i in ids)
    for p in doc.paragraphs:  # văn bản luôn ở dạng NFC
        assert unicodedata.is_normalized("NFC", p.text)


@pytest.mark.parametrize("name", CONTRACTS)
def test_word_resaved_fixture_gives_identical_result(name):
    """Word chia vụn run, thêm rsid, viết lại numbering — kết quả đọc phải không đổi."""
    a = parse_docx(contract(name))
    b = parse_docx(contract(name, word=True))
    key = lambda d: [(p.paragraph_id, p.text, p.numbering, p.in_table) for p in d.paragraphs]  # noqa: E731
    assert key(a) == key(b)


def test_table_cells_and_merged_cells():
    doc = parse_docx(contract("hd_mua_ban"))
    by_id = doc.by_id()
    assert by_id["t00r00c00p00"].text == "BẢNG KÊ HÀNG HÓA"  # ô gộp cả hàng
    assert "t00r00c01p00" not in by_id  # hàng gộp chỉ còn một ô
    assert by_id["t00r02c00p00"].text == "Thép cuộn D10"
    assert all(p.in_table for p in doc.paragraphs if p.paragraph_id.startswith("t"))


def test_nfd_source_becomes_nfc_and_tabs_collapse():
    by_id = parse_docx(contract("hd_dich_vu")).by_id()
    assert by_id["p0025"].text.startswith("Bên B không chịu trách nhiệm")
    assert by_id["p0008"].text == "Mã số thuế: 0100000001 Đại diện: Ông Trần Văn Mẫu – Giám đốc"
    assert (
        by_id["p0029"].text
        == 'Các bên giữ bí mật "thông tin mật" trong thời hạn 01 năm sau khi chấm dứt.'
    )


# ------------------------------------------------------------------ lỗi nạp tệp
def test_doc_extension_rejected(tmp_path):
    f = tmp_path / "cu.doc"
    f.write_bytes(b"x" * 100)
    with pytest.raises(DocumentLoadError, match=r"\.doc"):
        parse_docx(f)


def test_password_protected_detected(tmp_path):
    f = tmp_path / "mat_khau.docx"
    f.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512)
    with pytest.raises(DocumentLoadError, match="mật khẩu"):
        parse_docx(f)


def test_corrupt_and_wrong_zip(tmp_path):
    bad = tmp_path / "hong.docx"
    bad.write_bytes(b"PK\x03\x04 not really a zip")
    with pytest.raises(DocumentLoadError, match="hỏng"):
        parse_docx(bad)
    other = tmp_path / "khac.docx"
    with zipfile.ZipFile(other, "w") as z:
        z.writestr("hello.txt", "xin chào")
    with pytest.raises(DocumentLoadError, match=r"document\.xml"):
        parse_docx(other)
    with pytest.raises(DocumentLoadError, match="Không tìm thấy"):
        parse_docx(tmp_path / "khong_co.docx")


# ------------------------------------------------------------------ nội dung đặc biệt
def test_warnings_and_special_content(tmp_path):
    d = docx.Document()
    d.add_paragraph("Đoạn bình thường.")
    p = d.add_paragraph("Có ")
    p._p.append(
        parse_xml(
            f'<w:ins {nsdecls("w")} w:id="1" w:author="A" w:date="2026-01-01T00:00:00Z">'
            "<w:r><w:t>chữ thêm</w:t></w:r></w:ins>"
        )
    )
    p._p.append(
        parse_xml(
            f'<w:del {nsdecls("w")} w:id="2" w:author="A" w:date="2026-01-01T00:00:00Z">'
            "<w:r><w:delText> chữ xóa</w:delText></w:r></w:del>"
        )
    )
    tb = d.add_paragraph("Trước hộp")
    tb._p.append(
        parse_xml(
            f'<w:r {nsdecls("w")} xmlns:v="urn:schemas-microsoft-com:vml">'
            "<w:pict><v:shape><v:textbox><w:txbxContent>"
            "<w:p><w:r><w:t>NỘI DUNG TEXT BOX</w:t></w:r></w:p>"
            "</w:txbxContent></v:textbox></v:shape></w:pict></w:r>"
        )
    )
    d.element.body.insert(
        0,
        parse_xml(
            f"<w:sdt {nsdecls('w')}><w:sdtContent>"
            "<w:p><w:r><w:t>Trong content control</w:t></w:r></w:p>"
            "</w:sdtContent></w:sdt>"
        ),
    )
    path = tmp_path / "dac_biet.docx"
    d.save(path)

    doc = parse_docx(path)
    texts = [p.text for p in doc.paragraphs]
    assert texts[0] == "Trong content control"
    assert "Có chữ thêm" in texts  # bản sau khi chấp nhận: có phần thêm, không có phần xóa
    assert "Trước hộp" in texts and not any("TEXT BOX" in t for t in texts)
    joined = " ".join(doc.warnings)
    assert "Track Changes" in joined and "text box" in joined and "content control" in joined
