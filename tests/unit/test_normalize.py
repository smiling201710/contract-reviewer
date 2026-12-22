import unicodedata

import pytest
from cr_client.document_engine.normalize import normalize, normalize_text, utf16_len


def test_nfd_to_nfc_with_mapping():
    original = unicodedata.normalize("NFD", "phạt vi phạm")
    n = normalize(original)
    assert n.text == "phạt vi phạm"
    assert len(original) > len(n.text)
    s = n.text.index("vi phạm")
    o_start, o_end = n.to_original(s, s + len("vi phạm"))
    assert unicodedata.normalize("NFC", original[o_start:o_end]) == "vi phạm"


def test_whitespace_collapse_and_trim():
    original = "  Điều\t5.\u00a0\u00a0Phạt   vi\nphạm  "
    n = normalize(original)
    assert n.text == "Điều 5. Phạt vi phạm"
    s = n.text.index("Phạt")
    a, b = n.to_original(s, s + 4)
    assert original[a:b] == "Phạt"
    # dấu cách chuẩn hóa ánh xạ về cả cụm khoảng trắng gốc
    sp = n.text.index(" Phạt")
    a, b = n.to_original(sp, sp + 1)
    assert original[a:b] == "\u00a0\u00a0"


def test_quotes_and_invisible_chars():
    original = "“thông tin\u200b mật” và ‘bí mật’\u00ad"
    assert normalize_text(original) == "\"thông tin mật\" và 'bí mật'"


def test_mapping_roundtrip_every_char():
    original = unicodedata.normalize("NFD", "Bên  “A” trả\ttiền ") + "xong"
    n = normalize(original)
    for i, ch in enumerate(n.text):
        a, b = n.to_original(i, i + 1)
        chunk = normalize_text(original[a:b]) or " "
        assert chunk == ch


def test_out_of_range():
    n = normalize("abc")
    with pytest.raises(ValueError):
        n.to_original(1, 5)
    with pytest.raises(ValueError):
        n.to_original(2, 2)


def test_empty_and_utf16():
    assert normalize("   ").text == ""
    assert utf16_len("phạt") == 4
    assert utf16_len("a\U0001f600") == 3  # emoji chiếm 2 đơn vị UTF-16
