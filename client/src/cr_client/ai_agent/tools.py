"""Công cụ của agent hỏi đáp. Tất cả chạy ở client và chỉ đọc dữ liệu của phiên đang mở.

Không có công cụ ghi tệp, gọi mạng ra ngoài hay chạy lệnh. Mô hình chỉ *đề xuất* gọi công cụ;
client kiểm tra tên (danh sách cố định ``ToolName``) và tham số (model Pydantic) trước khi chạy.
Riêng ``reaudit_clause`` gọi máy chủ suy luận nội bộ, và kết quả chỉ là *đề xuất* rủi ro mới
(PENDING) để người dùng duyệt như mọi rủi ro khác. ``ask_user`` do đồ thị hỏi đáp xử lý (interrupt).

Kết quả công cụ là JSON (chuỗi), được cắt ngắn trước khi gửi lại mô hình.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from cr_shared.schemas import (
    MAX_MESSAGE_CHARS,
    ClauseItem,
    ContractMeta,
    Paragraph,
    RiskFinding,
    RiskLevel,
    ToolCall,
    ToolName,
    ToolSpec,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..knowledge import LawArticle, Playbook, law_date, select_playbook
from .host_client import HostClient, HostError
from .merger import FindingMerger
from .rag import BM25, KnowledgeItem, Retriever, knowledge_items
from .request_builder import audit_request
from .verifier import QuoteVerifier

TOOL_RESULT_CHARS = MAX_MESSAGE_CHARS - 500
CLAUSE_ID = r"^(c\d{2,3}|outline)$"


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchClausesArgs(_Args):
    query: str = Field(min_length=1, max_length=300, description="Nội dung cần tìm")
    k: int = Field(default=3, ge=1, le=5, description="Số điều khoản trả về")


class GetClauseArgs(_Args):
    clause_id: str = Field(pattern=CLAUSE_ID, description="Mã điều khoản, ví dụ c03")


class ListFindingsArgs(_Args):
    level: RiskLevel | None = Field(default=None, description="Lọc theo mức rủi ro")
    category: str | None = Field(default=None, max_length=50, description="Lọc theo nhóm")


class LookupArgs(_Args):
    query: str = Field(min_length=1, max_length=300, description="Nội dung cần tra")


class ReauditArgs(_Args):
    clause_id: str = Field(pattern=CLAUSE_ID, description="Mã điều khoản cần rà soát lại")
    focus: str = Field(min_length=1, max_length=300, description="Khía cạnh người dùng quan tâm")


class AskUserArgs(_Args):
    question: str = Field(min_length=1, max_length=300, description="Câu hỏi cho người dùng")


TOOLS: dict[str, tuple[type[_Args], str]] = {
    "search_clauses": (SearchClausesArgs, "Tìm điều khoản trong hợp đồng đang mở theo nội dung."),
    "get_clause": (GetClauseArgs, "Lấy nguyên văn một điều khoản theo mã (c01, c02…)."),
    "list_findings": (ListFindingsArgs, "Xem các rủi ro đã phát hiện và lựa chọn của người dùng."),
    "lookup_playbook": (LookupArgs, "Tra quy tắc Playbook của doanh nghiệp cho loại hợp đồng này."),
    "lookup_law": (LookupArgs, "Tra điều luật trích lục liên quan (đã lọc theo loại hợp đồng)."),
    "reaudit_clause": (ReauditArgs, "Rà soát lại một điều khoản theo khía cạnh người dùng hỏi."),
    "ask_user": (AskUserArgs, "Hỏi lại người dùng khi câu hỏi mơ hồ hoặc thiếu thông tin."),
}


def tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(name=name, description=desc, parameters=model.model_json_schema())
        for name, (model, desc) in TOOLS.items()
    ]


def parse_args(call: ToolCall) -> _Args:
    model, _desc = TOOLS[call.name]
    return model.model_validate(call.arguments)


def dump_result(data: dict) -> str:
    text = json.dumps(data, ensure_ascii=False)
    if len(text) <= TOOL_RESULT_CHARS:
        return text
    # cắt bớt phần văn bản dài nhất rồi dump lại để vẫn là JSON hợp lệ
    for key in ("text", "results", "findings", "new_findings"):
        if key in data and isinstance(data[key], str):
            data = {**data, key: data[key][: TOOL_RESULT_CHARS - 300] + "…", "truncated": True}
        elif key in data and isinstance(data[key], list):
            data = {**data, key: data[key][: max(1, len(data[key]) // 2)], "truncated": True}
        text = json.dumps(data, ensure_ascii=False)
        if len(text) <= TOOL_RESULT_CHARS:
            return text
    return json.dumps({"error": "Kết quả quá dài.", "truncated": True}, ensure_ascii=False)


def _snippet(text: str, n: int = 300) -> str:
    return text if len(text) <= n else text[: text.rfind(" ", 0, n)] + "…"


@dataclass
class ToolContext:
    """Dữ liệu của phiên mà công cụ được phép đọc."""

    paragraphs: list[Paragraph]
    clauses: list[ClauseItem]
    meta: ContractMeta
    findings: Callable[[], list[RiskFinding]]  # đọc tại thời điểm gọi (người dùng có thể vừa duyệt)
    playbooks: Sequence[Playbook]
    laws: Sequence[LawArticle]
    host: HostClient | None = None
    on_new_findings: Callable[[list[RiskFinding]], None] = lambda _f: None
    verifier: QuoteVerifier = field(default_factory=QuoteVerifier)


class ToolBox:
    def __init__(self, ctx: ToolContext):
        self.ctx = ctx
        self.clauses = {c.clause_id: c for c in ctx.clauses if c.text.strip()}
        self.by_id = {p.paragraph_id: p for p in ctx.paragraphs}
        searchable = [c for c in self.clauses.values()]
        self._clause_list = searchable
        self._clause_bm25 = BM25([f"{c.title}\n{c.text}" for c in searchable])
        _pb, rules = select_playbook(list(ctx.playbooks), ctx.meta.contract_type)
        self.rules = rules
        self.law_day = law_date(ctx.meta)
        items = knowledge_items(rules, ctx.laws, ctx.meta.contract_type, on=self.law_day)
        self._playbook = Retriever([i for i in items if i.kind == "PLAYBOOK_RULE"])
        self._law = Retriever([i for i in items if i.kind == "LAW_ARTICLE"])

    async def run(self, call: ToolCall) -> str:
        if call.name == "ask_user":
            return dump_result({"error": "ask_user do đồ thị xử lý."})
        try:
            args = parse_args(call)
        except ValidationError as exc:
            errs = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            return dump_result({"error": f"Tham số không hợp lệ cho {call.name}: {errs}"[:500]})
        handler = getattr(self, f"_{call.name}")
        return dump_result(await handler(args))

    # ------------------------------------------------------------------ từng công cụ
    async def _search_clauses(self, a: SearchClausesArgs) -> dict:
        scores = self._clause_bm25.scores(a.query)
        ranked = sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: -scores[i])[: a.k]
        return {
            "results": [
                {
                    "clause_id": self._clause_list[i].clause_id,
                    "title": self._clause_list[i].title,
                    "snippet": _snippet(self._clause_list[i].text),
                }
                for i in ranked
            ]
        }

    async def _get_clause(self, a: GetClauseArgs) -> dict:
        clause = self.clauses.get(a.clause_id)
        if clause is None:
            known = ", ".join(list(self.clauses)[:30])
            return {"error": f"Không có điều khoản {a.clause_id}. Các mã hợp lệ: {known}"}
        return {"clause_id": clause.clause_id, "title": clause.title, "text": clause.text}

    async def _list_findings(self, a: ListFindingsArgs) -> dict:
        items = [
            f
            for f in self.ctx.findings()
            if (a.level is None or f.risk_level == a.level)
            and (a.category is None or f.category.upper() == a.category.upper())
        ]
        return {
            "findings": [
                {
                    "finding_id": f.finding_id,
                    "clause_id": f.clause_id,
                    "risk_level": f.risk_level,
                    "category": f.category,
                    "quote": f.exact_quote,
                    "explanation": f.explanation,
                    "user_action": f.user_action,
                    "verified": f.span is not None,
                }
                for f in items[:20]
            ],
            "total": len(items),
        }

    @staticmethod
    def _lookup(retriever: Retriever, query: str) -> dict:
        found: list[KnowledgeItem] = retriever.search(query, k=4)
        return {"results": [{"ref_id": i.ref_id, "text": i.text} for i in found]}

    async def _lookup_playbook(self, a: LookupArgs) -> dict:
        return self._lookup(self._playbook, a.query)

    async def _lookup_law(self, a: LookupArgs) -> dict:
        out = self._lookup(self._law, a.query)
        out["note"] = "Điều luật là bản trích lục; kiểm tra hiệu lực trước khi dùng làm căn cứ."
        return out

    async def _reaudit_clause(self, a: ReauditArgs) -> dict:
        clause = self.clauses.get(a.clause_id)
        if clause is None or clause.clause_id == "c00":
            return {"error": f"Không rà soát lại được {a.clause_id}."}
        if self.ctx.host is None:
            return {"error": "Không có máy chủ suy luận."}
        retriever = Retriever(
            knowledge_items(self.rules, self.ctx.laws, self.ctx.meta.contract_type, on=self.law_day)
        )
        context = [i.to_context() for i in retriever.search(f"{a.focus}\n{clause.text}")]
        try:
            response = await self.ctx.host.infer(
                audit_request(self.ctx.meta, clause, context, focus=a.focus)
            )
            out = response.audit_output()
        except (HostError, ValueError) as exc:
            return {"error": f"Máy chủ không rà soát lại được: {exc}"}
        rule_ids = {r.id for r in self.rules if r.id is not None}
        merger = FindingMerger()
        merger.seed(self.ctx.findings())
        found = []
        for f in out.findings:
            v = self.ctx.verifier.locate(f.exact_quote, clause, self.by_id)
            found.append(
                RiskFinding(
                    finding_id="f000",
                    clause_id=clause.clause_id,
                    source="LLM",
                    risk_level=f.risk_level,
                    category=f.category,
                    rule_id=f.rule_id if f.rule_id in rule_ids else None,
                    exact_quote=v.matched_text if v.verified else f.exact_quote,
                    span=v.span,
                    match_score=v.score,
                    explanation=f.explanation,
                    legal_basis=f.legal_basis,
                    suggested_text=f.suggested_text,
                )
            )
        accepted = merger.add_many(found)
        if accepted:
            self.ctx.on_new_findings(accepted)
        return {
            "clause_id": clause.clause_id,
            "new_findings": [
                {
                    "finding_id": f.finding_id,
                    "risk_level": f.risk_level,
                    "category": f.category,
                    "quote": f.exact_quote,
                    "explanation": f.explanation,
                    "verified": f.span is not None,
                }
                for f in accepted
            ],
            "duplicates_skipped": len(found) - len(accepted),
        }


ALL_TOOL_NAMES: tuple[ToolName, ...] = tuple(TOOLS)  # type: ignore[assignment]
