"""NumberingResolver với numbering.xml/styles.xml tự dựng, phủ các trường hợp Word hay gặp."""

import json

import pytest
from cr_client.document_engine import normalize_text, parse_docx
from cr_client.document_engine.numbering import NumberingResolver, format_number
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from tests.conftest import CONTRACTS, FIXTURES

W = nsdecls("w")
SYMBOL_BULLET = "\uf0b7"  # ký tự bullet của font Symbol (vùng Private Use Area)


def lvl(i, fmt, text, start=1, extra=""):
    return (
        f'<w:lvl w:ilvl="{i}"><w:start w:val="{start}"/><w:numFmt w:val="{fmt}"/>'
        f'<w:lvlText w:val="{text}"/>{extra}</w:lvl>'
    )


def numbering(*parts):
    return parse_xml(f"<w:numbering {W}>{''.join(parts)}</w:numbering>")


def para(num_id=None, ilvl=None, style=None):
    ppr = ""
    if style:
        ppr += f'<w:pStyle w:val="{style}"/>'
    if num_id is not None:
        ilvl_xml = f'<w:ilvl w:val="{ilvl}"/>' if ilvl is not None else ""
        ppr += f'<w:numPr>{ilvl_xml}<w:numId w:val="{num_id}"/></w:numPr>'
    return parse_xml(f"<w:p {W}><w:pPr>{ppr}</w:pPr></w:p>")


def labels(resolver, paras):
    return [resolver.label_for(p) for p in paras]


@pytest.mark.parametrize(
    ("n", "fmt", "out"),
    [
        (4, "decimal", "4"),
        (4, "upperRoman", "IV"),
        (14, "lowerRoman", "xiv"),
        (1987, "upperRoman", "MCMLXXXVII"),
        (1, "lowerLetter", "a"),
        (27, "lowerLetter", "aa"),
        (28, "upperLetter", "BB"),
        (7, "decimalZero", "07"),
        (3, "none", ""),
        (5, "chineseCounting", "5"),
    ],
)
def test_format_number(n, fmt, out):
    assert format_number(n, fmt) == out


def test_multilevel_and_reset_of_deeper_levels():
    num = numbering(
        f'<w:abstractNum w:abstractNumId="1">{lvl(0, "decimal", "Điều %1.")}'
        f"{lvl(1, 'decimal', '%1.%2.')}"
        f"{lvl(2, 'lowerLetter', '%3)')}</w:abstractNum>",
        '<w:num w:numId="5"><w:abstractNumId w:val="1"/></w:num>',
    )
    r = NumberingResolver(num, None)
    seq = [(0,), (1,), (2,), (2,), (1,), (2,), (0,), (1,)]
    assert labels(r, [para(5, s[0]) for s in seq]) == [
        "Điều 1.",
        "1.1.",
        "a)",
        "b)",
        "1.2.",
        "a)",
        "Điều 2.",
        "2.1.",
    ]


def test_start_value_and_islgl():
    num = numbering(
        f'<w:abstractNum w:abstractNumId="1">{lvl(0, "upperRoman", "%1.", start=3)}'
        f"{lvl(1, 'lowerLetter', '%1.%2', extra='<w:isLgl/>')}</w:abstractNum>",
        '<w:num w:numId="1"><w:abstractNumId w:val="1"/></w:num>',
    )
    r = NumberingResolver(num, None)
    assert labels(r, [para(1, 0), para(1, 1), para(1, 1), para(1, 0)]) == [
        "III.",
        "3.1",
        "3.2",
        "IV.",
    ]


def test_nums_sharing_abstract_continue_and_start_override_restarts():
    num = numbering(
        f'<w:abstractNum w:abstractNumId="7">{lvl(0, "lowerLetter", "%1)")}</w:abstractNum>',
        '<w:num w:numId="1"><w:abstractNumId w:val="7"/></w:num>',
        '<w:num w:numId="2"><w:abstractNumId w:val="7"/></w:num>',
        '<w:num w:numId="3"><w:abstractNumId w:val="7"/>'
        '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>',
    )
    r = NumberingResolver(num, None)
    out = labels(r, [para(1, 0), para(1, 0), para(2, 0), para(3, 0), para(3, 0)])
    assert out == ["a)", "b)", "c)", "a)", "b)"]


def test_level_override_replaces_format():
    num = numbering(
        f'<w:abstractNum w:abstractNumId="1">{lvl(0, "decimal", "%1.")}</w:abstractNum>',
        f'<w:num w:numId="2"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0">'
        f"{lvl(0, 'upperLetter', 'Mục %1:')}</w:lvlOverride></w:num>",
    )
    assert labels(NumberingResolver(num, None), [para(2, 0), para(2, 0)]) == ["Mục A:", "Mục B:"]


def test_style_linked_numbering_with_based_on_chain():
    num = numbering(
        f'<w:abstractNum w:abstractNumId="1">{lvl(0, "decimal", "Điều %1.")}'
        f"{lvl(1, 'lowerLetter', '%2)')}</w:abstractNum>",
        '<w:num w:numId="9"><w:abstractNumId w:val="1"/></w:num>',
    )
    styles = parse_xml(
        f"<w:styles {W}>"
        '<w:style w:type="paragraph" w:styleId="Dieu"><w:pPr><w:numPr><w:ilvl w:val="0"/>'
        '<w:numId w:val="9"/></w:numPr></w:pPr></w:style>'
        '<w:style w:type="paragraph" w:styleId="DieuDam"><w:basedOn w:val="Dieu"/></w:style>'
        "</w:styles>"
    )
    r = NumberingResolver(num, styles)
    out = labels(
        r, [para(style="Dieu"), para(style="DieuDam"), para(style="Dieu", num_id=9, ilvl=1)]
    )
    assert out == ["Điều 1.", "Điều 2.", "a)"]


def test_no_numbering_cases():
    num = numbering(
        f'<w:abstractNum w:abstractNumId="1">{lvl(0, "bullet", SYMBOL_BULLET)}</w:abstractNum>',
        '<w:num w:numId="1"><w:abstractNumId w:val="1"/></w:num>',
    )
    r = NumberingResolver(num, None)
    assert r.label_for(para()) is None
    assert r.label_for(para(num_id=0, ilvl=0)) is None  # numId 0 = tắt đánh số
    assert r.label_for(para(num_id=42, ilvl=0)) is None  # numId không tồn tại
    assert r.label_for(para(num_id=1, ilvl=0)) == "•"  # bullet font Symbol -> •
    assert NumberingResolver(None, None).label_for(para(1, 0)) is None


@pytest.mark.parametrize("name", CONTRACTS)
def test_labels_match_what_word_displays(name):
    """Nhãn tính được khớp với nhãn Microsoft Word hiển thị (ListFormat.ListString, xuất bằng
    tools/word_labels.ps1 và lưu cùng mẫu)."""
    word = json.loads((FIXTURES / f"{name}.word_labels.json").read_text(encoding="utf-8-sig"))
    ours = [(p.text, p.numbering or "") for p in parse_docx(FIXTURES / f"{name}.docx").paragraphs]
    theirs = [(normalize_text(x["text"]), normalize_text(x["label"] or "")) for x in word]
    assert ours == theirs
