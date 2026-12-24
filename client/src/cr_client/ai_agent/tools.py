"""Công cụ của agent hỏi đáp. Tất cả chạy ở client và chỉ đọc dữ liệu của phiên đang mở.

Không có công cụ ghi tệp, gọi mạng ra ngoài hay chạy lệnh. Mô hình chỉ *đề xuất* gọi công cụ;
client kiểm tra tên (danh sách cố định ``ToolName``) và tham số (model Pydantic) trước khi chạy.
Riêng ``reaudit_clause`` gọi máy chủ suy luận nội bộ, và kết quả chỉ là *đề xuất* rủi ro mới
(PENDING) để người dùng duyệt như mọi rủi ro khác. ``ask_user`` do đồ thị hỏi đáp xử lý (interrupt).

Kết quả công cụ là JSON (chuỗi), được cắt ngắn trước khi gửi lại mô hình.
"""

from __future__ import annotations

import asyncio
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

from ..knowledge import LawArticle, Playbook, law_date, prompt_rules, rule_id_of, select_playbook
from .host_client import HostClient, HostError
from .law_search import (
    EXTRA_LAW_CHARS,
    EXTRA_LAW_SLOTS,
    full_law_index,
    law_context_text,
    with_extra_laws,
)
from .merger import FindingMerger
from .penalty_cap import drop_expired_cap
from .rag import BM25, KnowledgeItem, Retriever, knowledge_items
from .request_builder import audit_request
from .verifier import QuoteVerifier

TOOL_RESULT_CHARS = MAX_MESSAGE_CHARS - 500
PART_CHARS = 4500  # điều khoản dài hơn thì get_clause trả từng phần, không cắt mất đoạn cuối
LAW_RESULTS = 4
CLAUSE_ID = r"^(c\d{2,3}|outline)$"


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchClausesArgs(_Args):
    query: str = Field(min_length=1, max_length=300, description="Nội dung cần tìm")
    k: int = Field(default=3, ge=1, le=5, description="Số điều khoản trả về")


class GetClauseArgs(_Args):
    clause_id: str = Field(pattern=CLAUSE_ID, description="Mã điều khoản, ví dụ c03")
    part: int = Field(default=1, ge=1, le=50, description="Phần cần đọc nếu điều khoản dài")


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
    "get_clause": (
        GetClauseArgs,
        "Lấy nguyên văn một điều khoản theo mã (c01, c02…). Điều khoản dài được chia thành nhiều "
        "phần: kết quả có part/parts thì gọi lại với part tiếp theo để đọc hết.",
    ),
    "list_findings": (ListFindingsArgs, "Xem các rủi ro đã phát hiện và lựa chọn của người dùng."),
    "lookup_playbook": (LookupArgs, "Tra quy tắc Playbook của doanh nghiệp cho loại hợp đồng này."),
    "lookup_law": (
        LookupArgs,
        "Tra toàn văn Luật Thương mại, Bộ luật Dân sự, Bộ luật Lao động, Luật Sở hữu trí tuệ theo "
        "nội dung hoặc theo số điều (ví dụ: Điều 301 Luật Thương mại).",
    ),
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
            while len(json.dumps(data, ensure_ascii=False)) > TOOL_RESULT_CHARS:
                if len(data[key]) <= 1:
                    break
                data = {**data, key: data[key][: len(data[key]) // 2]}
        text = json.dumps(data, ensure_ascii=False)
        if len(text) <= TOOL_RESULT_CHARS:
            return text
    return json.dumps({"error": "Kết quả quá dài.", "truncated": True}, ensure_ascii=False)


def _snippet(text: str, n: int = 300) -> str:
    return text if len(text) <= n else text[: text.rfind(" ", 0, n)] + "…"


def split_parts(text: str, size: int = PART_CHARS) -> list[str]:
    """Chia văn bản thành các phần tối đa ``size`` ký tự, ưu tiên cắt ở cuối đoạn rồi cuối câu.
    Ghép các phần lại được đúng văn bản gốc."""
    parts = []
    while len(text) > size:
        cut = text.rfind("\n", 1, size) + 1
        if cut < size // 2:
            cut = max(cut, text.rfind(". ", 1, size) + 2 if ". " in text[1:size] else 0)
        if cut < size // 2:
            cut = max(cut, text.rfind(" ", 1, size) + 1) or size
        parts.append(text[:cut])
        text = text[cut:]
    return [*parts, text]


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
    full_context: bool = True  # đọc sẵn cả hợp đồng nếu máy chủ cho phép (xem direct_qa)
    extra_laws: int = EXTRA_LAW_SLOTS  # như ReviewPipeline, cho công cụ rà soát lại


class ToolBox:
    def __init__(self, ctx: ToolContext):
        self.ctx = ctx
        self.clauses = {c.clause_id: c for c in ctx.clauses if c.text.strip()}
        self.by_id = {p.paragraph_id: p for p in ctx.paragraphs}
        self.parts = {c.clause_id: split_parts(c.text) for c in self.clauses.values()}
        # tìm theo từng phần: nội dung nằm sâu trong điều khoản dài vẫn được trích đúng chỗ
        self._passages = [
            (c, i, part)
            for c in self.clauses.values()
            for i, part in enumerate(self.parts[c.clause_id])
        ]
        self._clause_bm25 = BM25([f"{c.title}\n{part}" for c, _i, part in self._passages])
        _pb, rules = select_playbook(prompt_rules(list(ctx.playbooks)), ctx.meta.contract_type)
        self.rules = rules
        self.law_day = law_date(ctx.meta)
        items = knowledge_items(rules, ctx.laws, ctx.meta.contract_type, on=self.law_day)
        self._playbook = Retriever([i for i in items if i.kind == "PLAYBOOK_RULE"])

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
        results: dict[str, dict] = {}
        for i in sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: -scores[i]):
            clause, part, text = self._passages[i]
            if clause.clause_id in results:
                continue
            if len(results) == a.k:
                break
            found = {
                "clause_id": clause.clause_id,
                "title": clause.title,
                "snippet": _snippet(text),
            }
            total = len(self.parts[clause.clause_id])
            if total > 1:
                found |= {"part": part + 1, "parts": total}
            results[clause.clause_id] = found
        return {"results": list(results.values())}

    async def _get_clause(self, a: GetClauseArgs) -> dict:
        clause = self.clauses.get(a.clause_id)
        if clause is None:
            known = ", ".join(list(self.clauses)[:30])
            return {"error": f"Không có điều khoản {a.clause_id}. Các mã hợp lệ: {known}"}
        parts = self.parts[a.clause_id]
        if a.part > len(parts):
            return {"error": f"{a.clause_id} chỉ có {len(parts)} phần."}
        out: dict = {"clause_id": clause.clause_id, "title": clause.title}
        if len(parts) > 1:
            out |= {"part": a.part, "parts": len(parts)}
            if a.part < len(parts):
                out["note"] = (
                    f"Mới là phần {a.part}/{len(parts)}: gọi get_clause với part={a.part + 1} "
                    "nếu chưa thấy nội dung cần tìm."
                )
        return {**out, "text": parts[a.part - 1]}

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
        """Nêu đích danh số điều thì trả đúng điều đó (kể cả đã bãi bỏ); không thì tìm."""
        index = await asyncio.to_thread(full_law_index)
        laws, unknown = index.mentioned(a.query)
        exact = bool(laws or unknown)
        if not exact:
            laws = [
                h.article
                for h in index.search(
                    a.query,
                    contract_type=self.ctx.meta.contract_type,
                    on=self.law_day,
                    k=LAW_RESULTS,
                    by_title=True,
                )
            ]
        out: dict = {"results": []}
        if unknown:
            out["not_found"] = unknown[:LAW_RESULTS]
        if len(laws) > LAW_RESULTS:
            out["more"] = [x.ref_id for x in laws[LAW_RESULTS:]][:20]
            laws = laws[:LAW_RESULTS]
        out["note"] = (
            "Xem validity trước khi dùng làm căn cứ. Dấu […] là chỗ đã lược bớt khoản; hỏi đúng "
            "số điều để xem đầy đủ hơn."
        )
        # tra đích danh thì ưu tiên nguyên văn; dài quá mức cho phép mới bớt trọn khoản
        limit = TOOL_RESULT_CHARS if exact else EXTRA_LAW_CHARS
        while True:
            out["results"] = [
                {
                    "ref_id": x.ref_id,
                    "text": law_context_text(x, a.query, self.law_day, limit),
                    "validity": x.validity_text(self.law_day),
                    "note": x.note or "",
                }
                for x in laws
            ]
            if limit <= 400 or len(json.dumps(out, ensure_ascii=False)) <= TOOL_RESULT_CHARS:
                return out
            limit = int(limit * 0.85)

    async def _reaudit_clause(self, a: ReauditArgs) -> dict:
        clause = self.clauses.get(a.clause_id)
        if clause is None or clause.clause_id == "c00":
            return {"error": f"Không rà soát lại được {a.clause_id}."}
        if self.ctx.host is None:
            return {"error": "Không có máy chủ suy luận."}
        retriever = Retriever(
            knowledge_items(self.rules, self.ctx.laws, self.ctx.meta.contract_type, on=self.law_day)
        )
        query = f"{a.focus}\n{clause.text}"
        context = with_extra_laws(
            retriever.search(query),
            query,
            contract_type=self.ctx.meta.contract_type,
            on=self.law_day,
            slots=self.ctx.extra_laws,
        )
        try:
            response = await self.ctx.host.infer(
                audit_request(self.ctx.meta, clause, context, focus=a.focus)
            )
            out = response.audit_output()
        except (HostError, ValueError) as exc:
            return {"error": f"Máy chủ không rà soát lại được: {exc}"}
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
                    rule_id=rule_id_of(self.rules, f.rule_id),
                    exact_quote=v.matched_text if v.verified else f.exact_quote,
                    span=v.span,
                    match_score=v.score,
                    explanation=f.explanation,
                    legal_basis=f.legal_basis,
                    suggested_text=f.suggested_text,
                )
            )
        found = drop_expired_cap(found, self.ctx.meta, self.ctx.laws)
        before = {f.finding_id for f in merger.findings}
        changed = merger.add_many(found)
        if changed:
            self.ctx.on_new_findings(changed)
        accepted = [f for f in changed if f.finding_id not in before]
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
