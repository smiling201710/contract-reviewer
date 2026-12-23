"""Chèn Word Comment vào đúng đoạn trích, giữ nguyên định dạng gốc.

Span tính trên văn bản đã chuẩn hóa; bộ xuất đổi về vị trí trong văn bản gốc của đoạn (bảng
ánh xạ của ``normalize``), tách run tại hai biên (sao chép ``w:rPr`` sang run mới) rồi gọi
``Document.add_comment`` của python-docx trên dãy run nằm giữa. Tệp gốc không bị thay đổi.
"""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import docx
from cr_shared.schemas import RISK_ORDER, MissingClause, RiskFinding, Span
from docx.oxml.ns import qn
from docx.text.run import Run
from lxml import etree

from .docx_walk import RunText, paragraph_map, paragraph_runs
from .normalize import normalize
from .parser import check_file

_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_W_T, _W_RPR = qn("w:t"), qn("w:rPr")

LEVEL_LABEL = {"HIGH": "CAO", "MEDIUM": "TRUNG BÌNH", "LOW": "THẤP"}


class ExportError(Exception):
    pass


@dataclass(frozen=True)
class CommentRequest:
    span: Span
    text: str


def _set_text(t_el: etree._Element, text: str) -> None:
    t_el.text = text
    t_el.set(_XML_SPACE, "preserve")


def _split_run(run: RunText, k: int) -> None:
    """Tách run thành hai tại ký tự thứ k (0 < k < độ dài run). Run mới mang cùng định dạng."""
    r = run.element
    right = copy.deepcopy(r)
    left_children, right_children = list(r), list(right)
    piece_texts = {id(el): txt for el, txt in run.pieces}

    pos = 0
    crossed = False  # đã đi qua điểm tách chưa
    for lc, rc in zip(left_children, right_children, strict=True):
        if lc.tag == _W_RPR:
            continue  # cả hai bên giữ định dạng
        if id(lc) in piece_texts:
            txt = piece_texts[id(lc)]
            end = pos + len(txt)
            if end <= k:
                right.remove(rc)
            elif pos >= k:
                r.remove(lc)
                crossed = True
            else:  # điểm tách nằm giữa một w:t
                _set_text(lc, txt[: k - pos])
                _set_text(rc, txt[k - pos :])
                crossed = True
            pos = end
        else:
            # phần tử không phải văn bản (drawing, fldChar...): giữ ở phía nó xuất hiện
            if crossed:
                r.remove(lc)
            else:
                right.remove(rc)
    r.addnext(right)


def _split_at(p: etree._Element, offset: int) -> None:
    for run in paragraph_runs(p):
        if run.start < offset < run.end:
            _split_run(run, offset - run.start)
            return


def _anchor_runs(p: etree._Element, span: Span) -> tuple[etree._Element, etree._Element]:
    runs = paragraph_runs(p)
    raw = "".join(t for run in runs for _, t in run.pieces)
    norm = normalize(raw)
    if span.end > len(norm.text):
        raise ExportError(
            f"Span {span.start}-{span.end} vượt quá độ dài đoạn {span.paragraph_id} "
            f"({len(norm.text)})"
        )
    o_start, o_end = norm.to_original(span.start, span.end)
    _split_at(p, o_start)
    _split_at(p, o_end)
    inside = [
        r for r in paragraph_runs(p) if r.start >= o_start and r.end <= o_end and r.end > r.start
    ]
    if not inside:
        raise ExportError(f"Không tìm thấy run cho đoạn trích trong {span.paragraph_id}")
    return inside[0].element, inside[-1].element


def _text_runs(p: etree._Element) -> list[etree._Element]:
    return [r.element for r in paragraph_runs(p) if r.end > r.start]


def export_comments(
    input_path: str | Path,
    requests: Iterable[CommentRequest],
    output_path: str | Path,
    author: str = "Contract Reviewer",
    initials: str = "CR",
    general: Iterable[str] = (),
) -> int:
    """Ghi tệp mới có comment cho từng yêu cầu. Trả về số comment đã thêm.

    ``general``: comment chung cho cả tài liệu, đặt ở đoạn đầu tiên có chữ.
    """
    src, dst = Path(input_path), Path(output_path)
    if src.resolve() == dst.resolve():
        raise ExportError("Không ghi đè tệp gốc: hãy chọn tên tệp khác.")
    check_file(src)
    document = docx.Document(str(src))
    pmap = paragraph_map(document.element.body)

    count = 0
    # đặt trước khi tách run: comment chung bao cả đoạn đầu, comment của trích dẫn nằm bên trong
    head = next((runs for p in pmap.values() if (runs := _text_runs(p))), None)
    for text in general:
        if head is None:
            break
        document.add_comment(
            [Run(head[0], None), Run(head[-1], None)], text=text, author=author, initials=initials
        )
        count += 1
    for req in requests:
        p = pmap.get(req.span.paragraph_id)
        if p is None:
            raise ExportError(f"Không có đoạn {req.span.paragraph_id} trong tài liệu")
        first, last = _anchor_runs(p, req.span)
        document.add_comment(
            [Run(first, None), Run(last, None)], text=req.text, author=author, initials=initials
        )
        count += 1
    try:
        document.save(str(dst))
    except PermissionError as exc:
        raise ExportError(
            f"Không ghi được {dst.name}: tệp đang mở trong Word hoặc không có quyền ghi."
        ) from exc
    return count


def add_comment_to_docx(
    input_path: str | Path, span: Span, comment: str, output_path: str | Path, **kwargs
) -> None:
    """Hàm của mini-lab M3: chèn một comment vào đoạn trích ``span``."""
    export_comments(input_path, [CommentRequest(span, comment)], output_path, **kwargs)


def comment_text(finding: RiskFinding, category: str | None = None) -> str:
    """Nội dung comment: mức rủi ro, giải thích, căn cứ, đề xuất (hoặc nội dung đã sửa)."""
    lines = [
        f"[Rủi ro {LEVEL_LABEL[finding.risk_level]}] {category or finding.category}",
        finding.explanation,
    ]
    if finding.legal_basis:
        lines.append(f"Căn cứ: {finding.legal_basis}")
    proposal = finding.final_text or finding.suggested_text
    if proposal:
        lines.append(f"Đề xuất: {proposal}")
    return "\n".join(lines)


def missing_text(missing: MissingClause, category: str | None = None) -> str:
    """Comment cho một điều khoản thiếu: tên, mức, lý do, nội dung gợi ý."""
    lines = [
        f"[Thiếu điều khoản · Rủi ro {LEVEL_LABEL[missing.risk_level]}] "
        f"{category or missing.category}",
        missing.reason,
    ]
    if missing.template_text:
        lines.append(f"Gợi ý bổ sung: {missing.template_text}")
    return "\n".join(lines)


def export_findings(
    input_path: str | Path,
    findings: Iterable[RiskFinding],
    output_path: str | Path,
    *,
    missing: Iterable[MissingClause] = (),
    category_names: Mapping[str, str] | None = None,
    **kwargs,
) -> int:
    """Xuất comment cho các rủi ro đã duyệt (ACCEPTED/EDITED) và có vị trí đã kiểm chứng.

    ``missing``: điều khoản thiếu, mức cao trước; không có chỗ trong văn bản nên đặt ở đầu tài liệu.
    ``category_names``: tên tiếng Việt của mã nhóm.
    """
    names = category_names or {}
    general = [
        missing_text(m, names.get(m.category))
        for m in sorted(missing, key=lambda m: RISK_ORDER[m.risk_level])
    ]
    reqs = [
        CommentRequest(f.span, comment_text(f, names.get(f.category)))
        for f in findings
        if f.span is not None and f.user_action in ("ACCEPTED", "EDITED")
    ]
    return export_comments(input_path, reqs, output_path, general=general, **kwargs)
