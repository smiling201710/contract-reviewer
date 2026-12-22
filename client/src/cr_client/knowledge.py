"""Tri thức phía client: Playbook (quan điểm của doanh nghiệp) và điều luật trích lục (cho RAG).

Đây là kiểu dữ liệu thuần; tầng storage chuyển qua lại với bảng SQLite, rule engine và RAG chỉ
làm việc với các kiểu này nên kiểm thử được mà không cần cơ sở dữ liệu.
"""

from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from importlib.resources import files
from typing import Any, Literal

from cr_shared.schemas import ContractMeta, ContractType, RiskLevel
from pydantic import BaseModel, ConfigDict, Field

CheckType = Literal["RULE", "LLM"]
LawStatus = Literal["IN_FORCE", "AMENDED", "EXPIRED", "UNVERIFIED"]


class PlaybookRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    playbook_id: int | None = None
    category: str = Field(min_length=1)
    rule_title: str = Field(min_length=1)
    standard_position: str  # quan điểm chuẩn của doanh nghiệp
    fallback_position: str | None = None  # mức có thể nhượng bộ
    severity_default: RiskLevel = "MEDIUM"
    legal_basis: str | None = None
    check_type: CheckType = "LLM"  # RULE: rule engine kiểm bằng code; LLM: đưa vào ngữ cảnh RAG
    params: dict[str, Any] = {}  # ngưỡng cho rule engine, vd {"check": "number_limit", "max": 8}
    enabled: bool = True

    @property
    def ref_id(self) -> str:
        return f"rule:{self.id}"

    def context_text(self) -> str:
        parts = [f"[{self.category}] {self.rule_title}: {self.standard_position}"]
        if self.fallback_position:
            parts.append(f"Có thể chấp nhận: {self.fallback_position}")
        if self.legal_basis:
            parts.append(f"Căn cứ: {self.legal_basis}")
        return " ".join(parts)


class Playbook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    name: str = Field(min_length=1)
    contract_type: ContractType
    version: int = Field(default=1, ge=1)
    description: str = ""
    rules: list[PlaybookRule] = []


class LawArticle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int | None = None
    code: str = Field(min_length=1)  # "LTM2005-301"
    law_name: str
    article_no: str
    title: str
    text: str = Field(min_length=1)
    effective_from: date | None = None
    status: LawStatus = "UNVERIFIED"
    contract_types: list[ContractType] = []  # rỗng = áp dụng mọi loại
    source_url: str | None = None
    # ngày cuối còn áp dụng (hợp đồng giao kết sau ngày này không dùng điều luật này)
    effective_to: date | None = None
    checked_on: date | None = None  # ngày đối chiếu với nguồn chính thức
    note: str | None = None  # sửa đổi, bãi bỏ, điều khoản chuyển tiếp
    # ngày lời văn mới có hiệu lực; trước ngày đó ``text`` vẫn là bản đang áp dụng
    amended_from: date | None = None

    @property
    def ref_id(self) -> str:
        return f"law:{self.code}"

    def amended_on(self, day: date | None) -> bool:
        """Tới ngày ``day`` thì lời văn trong ``text`` đã bị sửa, phải đối chiếu bản mới."""
        return self.amended_from is not None and day is not None and day >= self.amended_from

    def context_text(self, on: date | None = None, text: str | None = None) -> str:
        """Nội dung đưa vào ngữ cảnh; ``text``: bản rút gọn thay cho toàn văn điều luật."""
        head = f"Điều {self.article_no} {self.law_name} – {self.title}"
        if self.effective_to is not None:
            head += f" (áp dụng cho hợp đồng giao kết đến hết {self.effective_to:%d/%m/%Y})"
        if self.amended_on(on):
            head += (
                f" (CẢNH BÁO: điều này đã được sửa đổi từ {self.amended_from:%d/%m/%Y}, "
                "phải đối chiếu lời văn mới)"
            )
        return f"{head}: {self.text if text is None else text}"

    def applies_to(self, contract_type: str) -> bool:
        return not self.contract_types or contract_type in self.contract_types

    def in_force_on(self, day: date) -> bool:
        """Còn áp dụng cho hợp đồng giao kết ngày ``day``."""
        if self.status == "EXPIRED":
            return False
        if self.effective_from is not None and day < self.effective_from:
            return False
        return self.effective_to is None or day <= self.effective_to


def law_date(meta: ContractMeta | None, today: date | None = None) -> date:
    """Ngày dùng để chọn văn bản luật: ngày giao kết nếu biết, không thì hôm nay.

    Điều khoản chuyển tiếp (vd Điều 6 Luật 27/2026/QH16) áp dụng pháp luật tại thời điểm giao
    kết, nên hợp đồng đã ký trước khi luật đổi vẫn được rà theo luật cũ.
    """
    if meta is not None and meta.signed_on is not None:
        return meta.signed_on
    return today or date.today()


# tên nhóm của Playbook / luật cứng → tên nhóm mô hình được phép trả (CATEGORIES trong prompt)
_CANONICAL = {
    "PROBATION_SALARY": "SALARY",
    "LABOR_TERMINATION": "TERMINATION",
    "CROSS_REFERENCE": "REFERENCE",
    "PARTY_NAMES": "PARTY_NAME",
}


def canonical_category(category: str) -> str:
    """Một tên chung cho cùng một nhóm rủi ro, để gộp trùng và để chấm điểm."""
    return _CANONICAL.get(category, category)


GENERAL_TYPE = "OTHER"  # Playbook "Chung" áp dụng cho mọi loại hợp đồng


def select_playbook(
    playbooks: list[Playbook], contract_type: str
) -> tuple[Playbook | None, list[PlaybookRule]]:
    """Playbook riêng của loại hợp đồng (nếu có) và danh sách quy tắc = Chung + riêng."""
    general = [p for p in playbooks if p.contract_type == GENERAL_TYPE]
    specific = next(
        (p for p in playbooks if p.contract_type == contract_type != GENERAL_TYPE), None
    )
    rules = [r for p in general for r in p.rules]
    if specific is not None:
        rules += specific.rules
    return (specific or (general[0] if general else None)), rules


# Tăng khi đổi playbooks.json, và giữ bản cũ thành playbooks_v<n>.json để nâng cấp dữ liệu đã có.
DEFAULT_PLAYBOOKS_VERSION = 2


def _read_playbooks(name: str) -> list[Playbook]:
    data = json.loads(files("cr_client.assets").joinpath(name).read_text("utf-8"))
    return [Playbook.model_validate(p) for p in data["playbooks"]]


def load_default_playbooks(version: int = DEFAULT_PLAYBOOKS_VERSION) -> list[Playbook]:
    if version == DEFAULT_PLAYBOOKS_VERSION:
        return _read_playbooks("playbooks.json")
    return _read_playbooks(f"playbooks_v{version}.json")


def _read_laws(name: str) -> list[LawArticle]:
    data = json.loads(files("cr_client.assets").joinpath(name).read_text("utf-8"))
    return [LawArticle.model_validate(a) for a in data["articles"]]


def load_default_laws() -> list[LawArticle]:
    """Các điều luật trích lục: nạp vào cơ sở dữ liệu, có vector, dùng cho mọi lần rà soát."""
    return _read_laws("law_articles.json")


@lru_cache(maxsize=1)
def load_full_laws() -> tuple[LawArticle, ...]:
    """Toàn văn các luật (cả điều đã bãi bỏ): đọc từ asset khi cần, không vào cơ sở dữ liệu."""
    return tuple(_read_laws("law_full.json"))
