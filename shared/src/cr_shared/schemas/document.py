"""Lược đồ mô tả tài liệu đã tách: đoạn văn, điều khoản và vị trí trích dẫn.

Mọi offset (start, end) tính trên văn bản **đã chuẩn hóa NFC** của đoạn, theo đơn vị
ký tự Python (code point), nửa mở [start, end).
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

# "p0012" cho đoạn ở thân văn bản; "t03r02c01p00" cho đoạn trong ô bảng
# (có thể lồng: "t00r01c00t00r00c00p00").
PARAGRAPH_ID_RE = re.compile(r"^(p\d{4,}|(t\d{2,}r\d{2,}c\d{2,})+p\d{2,})$")


def _check_paragraph_id(value: str) -> str:
    if not PARAGRAPH_ID_RE.match(value):
        raise ValueError(f"paragraph_id không hợp lệ: {value!r}")
    return value


ParagraphId = Annotated[str, AfterValidator(_check_paragraph_id)]


class Span(BaseModel):
    """Vị trí một đoạn trích trong một đoạn văn."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paragraph_id: ParagraphId
    start: int = Field(ge=0)
    end: int = Field(ge=0)

    @model_validator(mode="after")
    def _order(self) -> Span:
        if self.end <= self.start:
            raise ValueError("Span phải có end > start")
        return self

    @property
    def length(self) -> int:
        return self.end - self.start


class Paragraph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    paragraph_id: ParagraphId
    text: str  # đã chuẩn hóa NFC, không gồm nhãn đánh số
    numbering: str | None = None  # "Điều 5." lấy từ numbering.xml
    style: str | None = None
    in_table: bool = False

    @property
    def display_text(self) -> str:
        """Văn bản kèm nhãn đánh số, như người đọc thấy trong Word."""
        return f"{self.numbering} {self.text}".strip() if self.numbering else self.text


class ClauseItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clause_id: str
    title: str
    paragraph_ids: list[ParagraphId] = Field(min_length=1)
    text: str
