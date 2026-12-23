"""Tri thức phía client: Playbook (quan điểm của doanh nghiệp) và điều luật trích lục (cho RAG).

Đây là kiểu dữ liệu thuần; tầng storage chuyển qua lại với bảng SQLite, rule engine và RAG chỉ
làm việc với các kiểu này nên kiểm thử được mà không cần cơ sở dữ liệu.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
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

    # số hiệu mô hình nhìn thấy, xem ``prompt_rules``; không lưu, không xuất ra JSON
    prompt_no: int | None = Field(default=None, exclude=True, repr=False)

    @property
    def ref_id(self) -> str:
        return f"rule:{self.id if self.prompt_no is None else self.prompt_no}"

    @property
    def in_prompt(self) -> bool:
        """Có đưa vào ngữ cảnh của mô hình không (``params["prompt_context"]``, mặc định có)."""
        return self.params.get("prompt_context", True) is not False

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

    def validity_text(self, on: date | None = None) -> str:
        """Một câu về hiệu lực, cho người đọc và cho công cụ hỏi đáp."""
        if self.status == "EXPIRED":
            since = f" từ {self.effective_to + timedelta(1):%d/%m/%Y}" if self.effective_to else ""
            return f"ĐÃ BỊ BÃI BỎ{since}, không dùng làm căn cứ"
        parts = []
        if on is not None and not self.in_force_on(on):
            parts.append(f"KHÔNG áp dụng cho hợp đồng giao kết ngày {on:%d/%m/%Y}")
        if self.effective_to is not None:
            parts.append(f"Áp dụng cho hợp đồng giao kết đến hết {self.effective_to:%d/%m/%Y}")
        if self.amended_from is not None:
            done = "Đã được" if self.amended_on(on) else "Sẽ được"
            parts.append(
                f"{done} sửa đổi từ {self.amended_from:%d/%m/%Y}, từ ngày đó phải đối chiếu "
                "lời văn mới"
            )
        return "; ".join(parts) or "Còn hiệu lực"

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


@lru_cache(maxsize=1)
def _trained_numbers() -> dict[tuple[str, str, str], int]:
    """Số hiệu của các quy tắc mặc định như lúc fine-tune: đếm theo thứ tự trong tệp, không đếm
    quy tắc không đưa vào prompt (thêm sau, mô hình chưa từng thấy)."""
    pairs = [(p.contract_type, r) for p in load_default_playbooks() for r in p.rules if r.in_prompt]
    return {(t, r.category, r.rule_title): n for n, (t, r) in enumerate(pairs, 1)}


def prompt_rules(playbooks: list[Playbook]) -> list[Playbook]:
    """Bản sao Playbook có ``prompt_no`` cố định, không phụ thuộc id trong cơ sở dữ liệu.

    Mô hình nhạy với số hiệu: cùng điều khoản, chỉ lệch số quy tắc (cài mới, khôi phục mặc định)
    là có thể bỏ sót rủi ro. Quy tắc người dùng thêm nhận số tiếp theo.
    """
    known = _trained_numbers()
    used: set[int] = set()
    extra = max(known.values(), default=0)
    out = []
    for p in playbooks:
        rules = []
        for r in p.rules:
            n = known.get((p.contract_type, r.category, r.rule_title))
            if n is None or n in used:
                extra += 1
                n = extra
            used.add(n)
            rules.append(r.model_copy(update={"prompt_no": n}))
        out.append(p.model_copy(update={"rules": rules}))
    return out


def rule_id_of(rules: list[PlaybookRule], number: int | None) -> int | None:
    """Số hiệu mô hình trả về → id trong cơ sở dữ liệu; None nếu mô hình bịa số."""
    if number is None:
        return None
    return next((r.id for r in rules if r.id is not None and r.ref_id == f"rule:{number}"), None)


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
DEFAULT_PLAYBOOKS_VERSION = 3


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
