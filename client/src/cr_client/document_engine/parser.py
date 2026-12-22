"""Đọc hợp đồng .docx thành danh sách đoạn văn đã chuẩn hóa (kể cả đoạn trong ô bảng)."""

from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import docx
from cr_shared.schemas import Paragraph
from docx.oxml.ns import qn
from lxml import etree

from .docx_walk import WalkReport, has_textbox, iter_paragraphs, paragraph_text
from .normalize import normalize_text
from .numbering import NumberingResolver

_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # .doc cũ hoặc .docx được mã hóa bằng mật khẩu


class DocumentLoadError(Exception):
    """Lỗi nạp tài liệu, thông điệp viết cho người dùng cuối."""


@dataclass
class ParsedDocument:
    path: Path
    file_hash: str
    paragraphs: list[Paragraph]
    warnings: list[str] = field(default_factory=list)

    def by_id(self) -> dict[str, Paragraph]:
        return {p.paragraph_id: p for p in self.paragraphs}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def check_file(path: Path) -> None:
    """Kiểm tra trước khi mở; ném DocumentLoadError với thông điệp dễ hiểu."""
    if not path.exists():
        raise DocumentLoadError(f"Không tìm thấy tệp: {path}")
    if path.suffix.lower() == ".doc":
        raise DocumentLoadError(
            "Định dạng .doc (Word 97–2003) không được hỗ trợ. "
            "Hãy mở bằng Word và lưu lại dưới dạng .docx."
        )
    with path.open("rb") as f:
        head = f.read(8)
    if head == _OLE_MAGIC:
        raise DocumentLoadError(
            "Tệp được bảo vệ bằng mật khẩu hoặc là định dạng Word cũ. "
            "Hãy gỡ mật khẩu (File → Info → Protect Document) và lưu lại dạng .docx."
        )
    if not zipfile.is_zipfile(path):
        raise DocumentLoadError("Tệp bị hỏng hoặc không phải tài liệu Word (.docx).")
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
    if "word/document.xml" not in names:
        raise DocumentLoadError("Tệp không phải tài liệu Word hợp lệ (thiếu word/document.xml).")


def _part_xml(document, reltype_suffix: str) -> etree._Element | None:
    for rel in document.part.rels.values():
        if rel.reltype.endswith(reltype_suffix) and not rel.is_external:
            part = rel.target_part
            el = getattr(part, "element", None)
            return el if el is not None else etree.fromstring(part.blob)
    return None


def _style_names(styles_el: etree._Element | None) -> dict[str, str]:
    names: dict[str, str] = {}
    if styles_el is None:
        return names
    for st in styles_el.iter(qn("w:style")):
        name_el = st.find(qn("w:name"))
        if name_el is not None:
            names[st.get(qn("w:styleId"))] = name_el.get(qn("w:val"))
    return names


def _collect_warnings(
    document, body: etree._Element, report: WalkReport, textboxes: int
) -> list[str]:
    warnings: list[str] = []
    if (
        next(body.iter(qn("w:ins")), None) is not None
        or next(body.iter(qn("w:del")), None) is not None
    ):
        warnings.append(
            "Tài liệu còn thay đổi chưa chấp nhận (Track Changes). "
            "Hệ thống đọc bản sau khi chấp nhận; "
            "nên chọn Accept All Changes trong Word trước khi rà soát."
        )
    if next(body.iter(qn("w:commentRangeStart")), None) is not None:
        warnings.append("Tài liệu đã có sẵn comment; comment mới sẽ được thêm bên cạnh.")
    if textboxes:
        warnings.append(f"Có {textboxes} text box: nội dung trong text box không được rà soát.")
    if report.content_controls:
        warnings.append(
            f"Có {report.content_controls} content control; nội dung bên trong vẫn được đọc."
        )
    if next(body.iter(qn("w:altChunk")), None) is not None:
        warnings.append("Có nội dung nhúng (altChunk) không đọc được.")
    footnotes = _part_xml(document, "/footnotes")
    if footnotes is not None:
        real = [fn for fn in footnotes.iter(qn("w:footnote")) if fn.get(qn("w:type")) is None]
        if real:
            warnings.append(f"Có {len(real)} chú thích cuối trang (footnote) không được rà soát.")
    return warnings


def parse_docx(path: str | Path) -> ParsedDocument:
    path = Path(path)
    check_file(path)
    try:
        document = docx.Document(str(path))
    except Exception as exc:  # python-docx ném nhiều loại lỗi khác nhau với file hỏng
        raise DocumentLoadError(f"Không mở được tài liệu Word: {exc}") from exc

    body = document.element.body
    styles_el = _part_xml(document, "/styles")
    resolver = NumberingResolver(_part_xml(document, "/numbering"), styles_el)
    style_names = _style_names(styles_el)

    report = WalkReport()
    paragraphs: list[Paragraph] = []
    textboxes = 0
    for wp in iter_paragraphs(body, report):
        label = resolver.label_for(wp.element)  # luôn gọi để bộ đếm đúng thứ tự
        if has_textbox(wp.element):
            textboxes += 1
        text = normalize_text(paragraph_text(wp.element))
        if not text and not label:
            continue
        ppr = wp.element.find(qn("w:pPr"))
        style_el = ppr.find(qn("w:pStyle")) if ppr is not None else None
        style_id = style_el.get(qn("w:val")) if style_el is not None else None
        paragraphs.append(
            Paragraph(
                paragraph_id=wp.paragraph_id,
                text=text,
                numbering=normalize_text(label) if label else None,
                style=style_names.get(style_id, style_id) if style_id else None,
                in_table=wp.in_table,
            )
        )

    return ParsedDocument(
        path=path,
        file_hash=_sha256(path),
        paragraphs=paragraphs,
        warnings=_collect_warnings(document, body, report, textboxes),
    )
