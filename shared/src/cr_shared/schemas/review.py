"""Lược đồ kết quả rà soát."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .document import Span

RiskLevel = Literal["HIGH", "MEDIUM", "LOW"]
UserAction = Literal["PENDING", "ACCEPTED", "EDITED", "IGNORED"]
ContractType = Literal["SERVICE", "SALE", "LABOR", "NDA", "OTHER"]
Party = Literal["A", "B", "NEUTRAL"]

RISK_ORDER: dict[str, int] = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


class ContractMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_type: ContractType
    is_commercial: bool  # có áp dụng Luật Thương mại 2005 không
    our_party: Party
    parties: list[str] = []
    contract_value: int | None = Field(default=None, ge=0)
    # ngày giao kết: quyết định văn bản luật nào áp dụng (vd Luật 27/2026/QH16 bãi bỏ chế tài
    # của Luật Thương mại với hợp đồng giao kết từ 01/01/2028)
    signed_on: date | None = None


class LLMFinding(BaseModel):
    """Tập con mà mô hình trả về. Giữ thật đơn giản để model nhỏ ít trả sai."""

    model_config = ConfigDict(extra="forbid")

    category: str  # "PENALTY", "PAYMENT", "TERMINATION"...
    risk_level: RiskLevel
    exact_quote: str = Field(min_length=1)
    explanation: str
    legal_basis: str | None = None
    suggested_text: str | None = None
    rule_id: int | None = None


class AuditClauseOutput(BaseModel):
    """Kết quả của task AUDIT_CLAUSE trên máy chủ."""

    model_config = ConfigDict(extra="forbid")

    findings: list[LLMFinding] = []


class ClassifyOutput(BaseModel):
    """Kết quả task CLASSIFY. Bên mình đại diện (our_party) do người dùng chọn, không do mô hình."""

    model_config = ConfigDict(extra="forbid")

    contract_type: ContractType
    is_commercial: bool
    parties: list[str] = []
    contract_value: int | None = Field(default=None, ge=0)


class RiskFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    finding_id: str
    clause_id: str
    source: Literal["RULE", "LLM"]
    risk_level: RiskLevel
    category: str
    rule_id: int | None = None
    exact_quote: str
    span: Span | None = None  # None = chưa kiểm chứng được vị trí
    match_score: float = Field(default=0.0, ge=0, le=100)
    explanation: str
    legal_basis: str | None = None
    suggested_text: str | None = None
    user_action: UserAction = "PENDING"
    final_text: str | None = None

    @property
    def verified(self) -> bool:
        return self.span is not None


class MissingClause(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: str
    reason: str
    risk_level: RiskLevel
    template_text: str | None = None


class MissingClauseOutput(BaseModel):
    """Kết quả task MISSING_CLAUSE: những mục trong danh sách cần có mà hợp đồng thật sự thiếu."""

    model_config = ConfigDict(extra="forbid")

    missing: list[MissingClause] = []


class ContractReviewResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meta: ContractMeta
    findings: list[RiskFinding]
    missing: list[MissingClause]
    model: str  # tag mô hình trên host, vd "ct-qwen-7b-q4km"
    adapter_version: str | None = None  # None = mô hình gốc
    prompt_version: str
    playbook_version: int
    warnings: list[str] = []
