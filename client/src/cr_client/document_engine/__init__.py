"""Module 3 – Xử lý tài liệu: đọc .docx, chuẩn hóa, đánh số, tách điều khoản, xuất comment."""

from .docx_exporter import (
    CommentRequest,
    ExportError,
    add_comment_to_docx,
    comment_text,
    export_comments,
    export_findings,
)
from .normalize import NormalizedText, normalize, normalize_text, utf16_len
from .parser import DocumentLoadError, ParsedDocument, parse_docx
from .segmenter import segment

__all__ = [
    "CommentRequest",
    "DocumentLoadError",
    "ExportError",
    "NormalizedText",
    "ParsedDocument",
    "add_comment_to_docx",
    "comment_text",
    "export_comments",
    "export_findings",
    "normalize",
    "normalize_text",
    "parse_docx",
    "segment",
    "utf16_len",
]
