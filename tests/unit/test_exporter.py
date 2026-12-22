import docx
import pytest
from cr_client.document_engine import (
    CommentRequest,
    ExportError,
    add_comment_to_docx,
    export_comments,
    export_findings,
    parse_docx,
)
from cr_shared.schemas import RiskFinding, Span
from docx.oxml.ns import qn

from tests.conftest import contract


def span_of(doc, pid, quote):
    text = doc.by_id()[pid].text
    i = text.index(quote)
    return Span(paragraph_id=pid, start=i, end=i + len(quote))


def anchored_texts(path):
    """{comment_id: văn bản nằm giữa commentRangeStart và commentRangeEnd}."""
    body = docx.Document(str(path)).element.body
    open_ids: set[str] = set()
    texts: dict[str, list[str]] = {}
    for el in body.iter():
        if el.tag == qn("w:commentRangeStart"):
            cid = el.get(qn("w:id"))
            open_ids.add(cid)
            texts[cid] = []
        elif el.tag == qn("w:commentRangeEnd"):
            open_ids.discard(el.get(qn("w:id")))
        elif el.tag == qn("w:t"):
            for cid in open_ids:
                texts[cid].append(el.text or "")
    return {k: "".join(v) for k, v in texts.items()}


QUOTES = [
    ("p0017", "thanh toán cho Bên B trong vòng 60 ngày kể"),  # vắt qua 3 run, run giữa in đậm
    ("p0022", "phạt 15% giá trị"),  # một phần của run in nghiêng
    ("p0025", "không chịu trách nhiệm"),  # văn bản gốc dạng NFD
    ("p0029", '"thông tin mật"'),  # gốc là dấu nháy cong
    ("t00r02c02p00", "trong vòng 60 ngày"),  # ô bảng
]


@pytest.mark.parametrize("word", [False, True], ids=["python-docx", "word-resaved"])
def test_comments_anchor_exact_text(tmp_path, word):
    src = contract("hd_dich_vu", word=word)
    doc = parse_docx(src)
    reqs = [
        CommentRequest(span_of(doc, pid, q), f"Nhận xét {i}") for i, (pid, q) in enumerate(QUOTES)
    ]
    out = tmp_path / "out.docx"
    assert export_comments(src, reqs, out) == len(QUOTES)

    anchors = anchored_texts(out)
    expected = [
        "thanh toán cho Bên B trong vòng 60 ngày kể",
        "phạt 15% giá trị",
        "không chịu trách nhiệm",
        "“thông tin mật”",
        "trong vòng 60 ngày",
    ]
    from cr_client.document_engine import normalize_text

    assert sorted(normalize_text(v) for v in anchors.values()) == sorted(
        normalize_text(e) for e in expected
    )
    comments = list(docx.Document(str(out)).comments)
    assert [c.text for c in comments] == [f"Nhận xét {i}" for i in range(len(QUOTES))]

    # văn bản và nhãn của tài liệu không đổi
    key = lambda d: [(p.paragraph_id, p.text, p.numbering) for p in d.paragraphs]  # noqa: E731
    assert key(parse_docx(out)) == key(doc)


def test_split_run_keeps_formatting(tmp_path):
    src = contract("hd_dich_vu")
    doc = parse_docx(src)
    out = tmp_path / "out.docx"
    add_comment_to_docx(src, span_of(doc, "p0022", "phạt 15% giá trị"), "Phạt vượt 8%", out)
    para = next(p for p in docx.Document(str(out)).paragraphs if "phạt 15%" in p.text)
    runs = [
        (r.text, r.italic, r.font.size.pt if r.font.size else None) for r in para.runs if r.text
    ]
    assert ("phạt 15% giá trị", True, 12.0) in runs
    assert (" phần nghĩa vụ bị vi phạm", True, 12.0) in runs  # phần còn lại giữ định dạng


def test_multiline_comment_and_findings_filter(tmp_path):
    src = contract("hd_mua_ban")
    doc = parse_docx(src)
    base = dict(
        clause_id="c05",
        source="LLM",
        risk_level="HIGH",
        category="PENALTY",
        exact_quote="phạt 12% giá trị hợp đồng",
        explanation="Vượt trần 8% (HĐ thương mại).",
        legal_basis="Điều 301 Luật Thương mại 2005",
        suggested_text="phạt 8% giá trị phần vi phạm",
    )
    sp = span_of(doc, "p0018", "phạt 12% giá trị hợp đồng")
    findings = [
        RiskFinding(finding_id="f1", span=sp, user_action="ACCEPTED", **base),
        RiskFinding(finding_id="f2", span=sp, user_action="IGNORED", **base),
        RiskFinding(finding_id="f3", span=None, user_action="ACCEPTED", **base),  # chưa kiểm chứng
        RiskFinding(finding_id="f4", span=sp, user_action="EDITED", final_text="phạt 5%", **base),
    ]
    out = tmp_path / "out.docx"
    assert export_findings(src, findings, out) == 2
    texts = [c.text for c in docx.Document(str(out)).comments]
    assert texts[0].split("\n") == [
        "[Rủi ro CAO] PENALTY",
        "Vượt trần 8% (HĐ thương mại).",
        "Căn cứ: Điều 301 Luật Thương mại 2005",
        "Đề xuất: phạt 8% giá trị phần vi phạm",
    ]
    assert texts[1].endswith("Đề xuất: phạt 5%")


def test_export_errors(tmp_path):
    src = contract("hd_dich_vu")
    with pytest.raises(ExportError, match="ghi đè"):
        export_comments(src, [], src)
    with pytest.raises(ExportError, match="Không có đoạn"):
        export_comments(
            src,
            [CommentRequest(Span(paragraph_id="p9999", start=0, end=1), "x")],
            tmp_path / "a.docx",
        )
    with pytest.raises(ExportError, match="vượt quá"):
        export_comments(
            src,
            [CommentRequest(Span(paragraph_id="p0011", start=0, end=500), "x")],
            tmp_path / "b.docx",
        )
