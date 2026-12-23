"""Đồ thị rà soát hợp đồng (LangGraph), Module 4.

    health → classify → confirm ──(chưa chắc loại HĐ / chưa chọn bên)──► interrupt: hỏi người dùng
           → rules (luật cứng) → missing (xác nhận điều khoản thiếu) → prepare (chỉ mục RAG)
           → Send × N ─► [audit_clause: audit → verify ─(trích dẫn sai, lần đầu)─► audit
                                                   └─► accept]
           → finalize → ContractReviewResult

- Mỗi điều khoản là một nhánh ``Send`` chạy song song; số yêu cầu đồng thời tới máy chủ bị giới
  hạn bằng semaphore (mặc định 2, khớp OLLAMA_NUM_PARALLEL).
- Có checkpointer thì trạng thái được lưu sau mỗi bước: ứng dụng tắt giữa chừng, lần sau chạy tiếp
  (``resume``) chỉ làm những nhánh chưa xong.
- Lùi dần khi máy chủ lỗi: không có embedding thì RAG chỉ dùng BM25; không gọi được máy chủ thì
  chỉ trả kết quả luật cứng (kèm cảnh báo). Sai token / lệch phiên bản API thì dừng hẳn.
- Hủy: hủy coroutine ``run``/``resume`` (CancelledError lan xuống mọi yêu cầu HTTP đang chờ).
"""

from __future__ import annotations

import asyncio
import operator
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, Any, Literal, Protocol, TypedDict

from cr_shared.schemas import (
    MAX_CONTEXT_ITEMS,
    RISK_ORDER,
    ClauseItem,
    ContractMeta,
    ContractReviewResult,
    HealthResponse,
    InferRequest,
    InferResponse,
    LLMFinding,
    MissingClause,
    Paragraph,
    Party,
    RiskFinding,
)
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send, interrupt
from pydantic import BaseModel, ConfigDict

from ..knowledge import (
    LawArticle,
    Playbook,
    PlaybookRule,
    law_date,
    prompt_rules,
    rule_id_of,
    select_playbook,
)
from ..rules import RuleEngine, detect_signed_on
from .checkpoint import make_serializer
from .host_client import HostClient, HostError, HostUnauthorized, HostVersionMismatch
from .law_search import EXTRA_LAW_SLOTS, full_law_index, with_extra_laws
from .merger import FindingMerger, upsert_findings
from .penalty_cap import drop_expired_cap
from .rag import KnowledgeItem, Retriever, knowledge_items
from .request_builder import (
    audit_request,
    backend_id,
    cache_key,
    classify_request,
    guess_meta,
    missing_request,
    outline_clause,
    retry_feedback,
)
from .verifier import QuoteVerifier

RULES_ONLY_MODEL = "rule-engine-only"
TYPE_NAMES = {
    "SERVICE": "dịch vụ",
    "SALE": "mua bán hàng hóa",
    "LABOR": "lao động",
    "NDA": "bảo mật",
    "OTHER": "loại khác",
}
MAX_AUDIT_ATTEMPTS = 2  # lần đầu + hỏi lại 1 lần khi trích dẫn sai


# ====================================================================== giao diện ngoài
class ResponseCache(Protocol):
    def get(self, key: str) -> str | None: ...
    def put(self, key: str, task: str, response_json: str) -> None: ...


class VectorStore(Protocol):
    def stale_items(
        self, model: str, items: Sequence[tuple[str, int, str]]
    ) -> list[tuple[str, int, str]]: ...
    def put(self, model: str, entries) -> None: ...
    def search(
        self,
        model: str,
        query: Sequence[float],
        allowed: set[tuple[str, int]] | None = None,
        k: int = 6,
    ) -> list[tuple[str, int, float]]: ...


@dataclass
class PipelineEvents:
    """Callback gọi từ luồng chạy đồ thị (worker). Mặc định không làm gì."""

    on_stage: Callable[[str], None] = lambda _s: None
    on_meta: Callable[[ContractMeta], None] = lambda _m: None
    on_progress: Callable[[int, int, str], None] = lambda _d, _t, _l: None
    on_findings: Callable[[list[RiskFinding]], None] = lambda _f: None
    on_warning: Callable[[str], None] = lambda _w: None


@dataclass
class PipelineInput:
    paragraphs: list[Paragraph]
    clauses: list[ClauseItem]
    meta: ContractMeta | None = None  # None: để máy chủ phân loại
    our_party: Party | None = "NEUTRAL"  # None: chưa chọn -> đồ thị hỏi người dùng


class UserQuestion(BaseModel):
    """Nội dung của interrupt: đồ thị dừng lại chờ người dùng xác nhận thông tin hợp đồng."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["CONFIRM_META"] = "CONFIRM_META"
    text: str
    proposed: ContractMeta  # đề xuất của mô hình / nhận diện từ khóa; người dùng sửa rồi trả về
    ask_type: bool
    ask_party: bool
    reasons: list[str] = []


AskUser = Callable[[UserQuestion], Awaitable[ContractMeta]]


def default_answer(q: UserQuestion) -> ContractMeta:
    """Không có người để hỏi (chạy nền, kiểm thử): nhận đề xuất, bên mình = trung lập."""
    return q.proposed


# ====================================================================== trạng thái
def _last(old: Any, new: Any) -> Any:
    return new if new is not None else old


class ReviewState(TypedDict, total=False):
    paragraphs: list[Paragraph]
    clauses: list[ClauseItem]
    given_meta: ContractMeta | None
    our_party: Party | None
    host_ok: bool
    meta: ContractMeta
    guess: ContractMeta
    classified_by_host: bool
    missing: list[MissingClause]
    playbook_version: int
    findings: Annotated[list[RiskFinding], upsert_findings]
    warnings: Annotated[list[str], operator.add]
    model: Annotated[str | None, _last]
    adapter_version: Annotated[str | None, _last]
    prompt_version: Annotated[str | None, _last]
    result: ContractReviewResult


class ClauseInput(TypedDict):
    clause_id: str
    meta: ContractMeta


class ClauseOutput(TypedDict, total=False):
    findings: Annotated[list[RiskFinding], upsert_findings]
    warnings: Annotated[list[str], operator.add]
    model: Annotated[str | None, _last]
    adapter_version: Annotated[str | None, _last]
    prompt_version: Annotated[str | None, _last]


class ClauseState(ClauseOutput, total=False):
    clause_id: str
    meta: ContractMeta
    attempt: int
    failed: bool
    raw: list[LLMFinding]
    checked: list[RiskFinding]
    first: list[RiskFinding]
    feedback: str | None


def sort_findings(findings: list[RiskFinding], order_of: dict[str, int]) -> list[RiskFinding]:
    """Mức cao trước; cùng mức thì theo vị trí trong văn bản."""

    def key(f: RiskFinding):
        pos = (order_of.get(f.span.paragraph_id, 10**9), f.span.start) if f.span else (10**9, 0)
        return (RISK_ORDER[f.risk_level], *pos)

    return sorted(findings, key=key)


def _model_info(response: InferResponse) -> dict:
    return {
        "model": response.model,
        "adapter_version": response.adapter_version,
        "prompt_version": response.prompt_version,
    }


# ====================================================================== phụ thuộc lúc chạy
@dataclass
class _Deps:
    """Những thứ không nằm trong checkpoint: kết nối máy chủ, bộ đệm, chỉ mục RAG, callback."""

    host: HostClient
    playbooks: list[Playbook]
    laws: list[LawArticle]
    vectors: VectorStore | None
    cache: ResponseCache | None
    limit: int
    verifier: QuoteVerifier
    confirm_missing: bool
    events: PipelineEvents
    extra_laws: int = EXTRA_LAW_SLOTS
    merger: FindingMerger = field(default_factory=FindingMerger)
    health: HealthResponse | None = None
    health_checked: bool = False
    paragraphs: dict[str, Paragraph] = field(default_factory=dict)
    clauses: dict[str, ClauseItem] = field(default_factory=dict)
    done: int = 0
    total: int = 0
    _sem: asyncio.Semaphore | None = None
    _rag_lock: asyncio.Lock | None = None
    _rag: tuple[tuple[str, date], Retriever, dict[str, list[float]], list[str]] | None = None

    def load_document(self, paragraphs: list[Paragraph], clauses: list[ClauseItem]) -> None:
        self.paragraphs = {p.paragraph_id: p for p in paragraphs}
        self.clauses = {c.clause_id: c for c in clauses}

    @property
    def audit_clauses(self) -> list[ClauseItem]:
        return [c for c in self.clauses.values() if c.clause_id != "c00" and c.text.strip()]

    async def ensure_health(self) -> HealthResponse | None:
        if not self.health_checked:
            self.health_checked = True
            try:
                self.health = await self.host.health()
            except (HostUnauthorized, HostVersionMismatch):
                raise
            except HostError:
                self.health = None
        return self.health

    def rules_for(self, contract_type: str) -> tuple[Playbook | None, list[PlaybookRule]]:
        return select_playbook(self.playbooks, contract_type)

    async def infer(self, request: InferRequest) -> InferResponse:
        if self._sem is None:
            self._sem = asyncio.Semaphore(self.limit)
        health = self.health
        key = None
        if self.cache is not None and health is not None:
            key = cache_key(request, backend_id(self.host.name, health))
            cached = self.cache.get(key)
            if cached is not None:
                return InferResponse.model_validate_json(cached)
        async with self._sem:
            response = await self.host.infer(request)
        if self.cache is not None and key is not None:
            self.cache.put(key, request.task, response.model_dump_json())
        return response

    async def rag(self, meta: ContractMeta) -> tuple[Retriever, dict[str, list[float]], list[str]]:
        """Chỉ mục tri thức + vector của các điều khoản; tính một lần cho mỗi lần chạy."""
        if self._rag_lock is None:
            self._rag_lock = asyncio.Lock()
        async with self._rag_lock:
            key = (meta.contract_type, law_date(meta))
            if self._rag is not None and self._rag[0] == key:
                return self._rag[1], self._rag[2], []
            _pb, rules = self.rules_for(meta.contract_type)
            items = knowledge_items(rules, self.laws, meta.contract_type, on=key[1])
            if self.extra_laws > 0:  # lần đầu mất vài phần mười giây: không chặn vòng lặp sự kiện
                await asyncio.to_thread(full_law_index)
            warnings: list[str] = []
            retriever, clause_vectors = Retriever(items), {}
            health = await self.ensure_health()
            model = health.embed_model if health else None
            if self.vectors is not None and model:
                try:
                    retriever, clause_vectors = await self._vector_index(items, model)
                except HostError as exc:
                    warnings.append(f"Không lấy được embedding ({exc}); RAG chỉ dùng BM25.")
            self._rag = (key, retriever, clause_vectors, warnings)
            return retriever, clause_vectors, warnings

    async def _vector_index(self, items: list[KnowledgeItem], model: str):
        vectors = self.vectors
        assert vectors is not None
        stale = vectors.stale_items(model, [(i.kind, i.item_id, i.text) for i in items])
        if stale:
            resp = await self.host.embed([t for _, _, t in stale])
            if resp.model != model:
                raise HostError(f"máy chủ đổi model embedding ({resp.model} ≠ {model})")
            vectors.put(
                model, [(k, i, t, v) for (k, i, t), v in zip(stale, resp.vectors, strict=True)]
            )
        clauses = self.audit_clauses
        resp = await self.host.embed([f"{c.title}\n{c.text}" for c in clauses])
        clause_vectors = {c.clause_id: v for c, v in zip(clauses, resp.vectors, strict=True)}
        retriever = Retriever(items, lambda q, allowed, k: vectors.search(model, q, allowed, k))
        return retriever, clause_vectors

    def to_finding(
        self, f: LLMFinding, clause: ClauseItem, rules: list[PlaybookRule]
    ) -> RiskFinding:
        v = self.verifier.locate(f.exact_quote, clause, self.paragraphs)
        return RiskFinding(
            finding_id="f000",
            clause_id=clause.clause_id,
            source="LLM",
            risk_level=f.risk_level,
            category=f.category,
            rule_id=rule_id_of(rules, f.rule_id),  # chặn id bịa (khóa ngoại)
            exact_quote=v.matched_text if v.verified else f.exact_quote,
            span=v.span,
            match_score=v.score,
            explanation=f.explanation,
            legal_basis=f.legal_basis,
            suggested_text=f.suggested_text,
        )

    def accept(self, found: list[RiskFinding]) -> list[RiskFinding]:
        accepted = self.merger.add_many(found)
        if accepted:
            self.events.on_findings(accepted)
        return accepted


def _missing_code(raw: str, by_category: dict[str, PlaybookRule]) -> str:
    """Mã nhóm mà mô hình trả cho MISSING_CLAUSE → mã Playbook.

    Mô hình thật (đo ở spike S3) hay chép nguyên ``[rule:11]`` hoặc ``[FORCE_MAJEURE]`` từ dòng
    ngữ cảnh thay vì ``FORCE_MAJEURE``: chấp nhận cả mã nhóm lẫn ref_id, có hoặc không ngoặc.
    """
    code = raw.strip().strip("[]").strip()
    if code in by_category:
        return code
    by_ref = {r.ref_id: c for c, r in by_category.items()}
    return by_ref.get(code, code.upper())


# ====================================================================== xây đồ thị
def _clause_graph(d: _Deps):
    async def audit(s: ClauseState) -> dict:
        clause = d.clauses[s["clause_id"]]
        meta = s["meta"]
        attempt = s.get("attempt", 0)
        retriever, qvecs, _w = await d.rag(meta)
        query = f"{clause.title}\n{clause.text}"
        context = with_extra_laws(
            retriever.search(query, qvecs.get(clause.clause_id)),
            query,
            contract_type=meta.contract_type,
            on=law_date(meta),
            slots=d.extra_laws,
        )
        feedback = s.get("feedback") if attempt else None
        try:
            if await d.ensure_health() is None:
                raise HostError("máy chủ không sẵn sàng")
            response = await d.infer(audit_request(meta, clause, context, feedback))
            out = response.audit_output()
        except (HostUnauthorized, HostVersionMismatch):
            raise
        except (HostError, ValueError) as exc:
            msg = (
                f"{clause.title}: hỏi lại thất bại ({exc}); giữ phát hiện chưa kiểm chứng."
                if attempt
                else f"{clause.title}: bỏ qua do lỗi máy chủ ({exc})."
            )
            return {"attempt": attempt + 1, "failed": True, "warnings": [msg]}
        return {
            "attempt": attempt + 1,
            "failed": False,
            "raw": out.findings,
            **_model_info(response),
        }

    def verify(s: ClauseState) -> dict:
        if s.get("failed"):
            return {}
        clause = d.clauses[s["clause_id"]]
        _pb, rules = d.rules_for(s["meta"].contract_type)
        found = [d.to_finding(f, clause, rules) for f in s.get("raw", [])]
        checked = drop_expired_cap(found, s["meta"], d.laws)
        bad = [r.exact_quote for r in checked if r.span is None]
        update: dict = {"checked": checked, "feedback": retry_feedback(bad) if bad else None}
        if s["attempt"] == 1:
            update["first"] = checked
        return update

    def after_verify(s: ClauseState) -> str:
        retry = not s.get("failed") and s.get("feedback") and s["attempt"] < MAX_AUDIT_ATTEMPTS
        return "audit" if retry else "accept"

    def accept(s: ClauseState) -> dict:
        clause = d.clauses[s["clause_id"]]
        if s["attempt"] == 1:
            found = [] if s.get("failed") else s.get("checked", [])
        elif s.get("failed"):  # hỏi lại lỗi: giữ kết quả lần đầu (kể cả chưa kiểm chứng)
            found = s.get("first", [])
        else:  # trích dẫn đúng của lần đầu + toàn bộ lần hỏi lại
            found = [f for f in s.get("first", []) if f.span is not None] + s.get("checked", [])
        accepted = d.accept(found)
        d.done += 1
        d.events.on_progress(d.done, d.total, clause.title)
        return {"findings": accepted}

    g = StateGraph(ClauseState, input_schema=ClauseInput, output_schema=ClauseOutput)
    g.add_node("audit", audit)
    g.add_node("verify", verify)
    g.add_node("accept", accept)
    g.add_edge(START, "audit")
    g.add_edge("audit", "verify")
    g.add_conditional_edges("verify", after_verify, ["audit", "accept"])
    g.add_edge("accept", END)
    return g.compile()


def build_review_graph(d: _Deps) -> StateGraph:
    ev = d.events

    async def health(s: ReviewState) -> dict:
        ev.on_stage("Kiểm tra máy chủ suy luận")
        d.health_checked = True
        try:
            d.health = await d.host.health()
        except (HostUnauthorized, HostVersionMismatch):
            raise  # cấu hình sai: báo người dùng sửa, không âm thầm chạy thiếu
        except HostError as exc:
            d.health = None
            msg = f"Chưa có đánh giá của AI, chỉ có kết quả của quy tắc cố định (luật cứng). {exc}"
            ev.on_warning(msg)
            return {"host_ok": False, "warnings": [msg]}
        return {"host_ok": True}

    async def classify(s: ReviewState) -> dict:
        out = await _classify(s)
        meta = out["meta"]
        if meta.signed_on is None:
            signed = detect_signed_on(s["paragraphs"])
            out["meta"] = meta.model_copy(update={"signed_on": signed})
            out["guess"] = out["guess"].model_copy(update={"signed_on": signed})
        return out

    async def _classify(s: ReviewState) -> dict:
        ev.on_stage("Phân loại hợp đồng")
        outline = outline_clause(s["paragraphs"], s["clauses"])
        guess = guess_meta(outline.text, s.get("our_party") or "NEUTRAL")
        given = s.get("given_meta")
        if given is not None:
            return {"meta": given, "guess": guess, "classified_by_host": True}
        if s.get("host_ok") and await d.ensure_health() is not None:
            try:
                response = await d.infer(classify_request(outline))
                out = response.classify_output()
                meta = ContractMeta(
                    contract_type=out.contract_type,
                    is_commercial=out.is_commercial,
                    our_party=s.get("our_party") or "NEUTRAL",
                    parties=out.parties,
                    contract_value=out.contract_value,
                )
                return {
                    "meta": meta,
                    "guess": guess,
                    "classified_by_host": True,
                    **_model_info(response),
                }
            except (HostUnauthorized, HostVersionMismatch):
                raise
            except (HostError, ValueError) as exc:
                msg = f"Không phân loại được bằng máy chủ ({exc}); dùng nhận diện theo từ khóa."
                ev.on_warning(msg)
                return {
                    "meta": guess,
                    "guess": guess,
                    "classified_by_host": False,
                    "warnings": [msg],
                }
        return {"meta": guess, "guess": guess, "classified_by_host": False}

    def confirm(s: ReviewState) -> dict:
        meta, guess = s["meta"], s["guess"]
        reasons: list[str] = []
        ask_type = False
        if s.get("given_meta") is None:
            if not s.get("classified_by_host"):
                reasons.append("Máy chủ không phân loại được; loại hợp đồng chỉ đoán theo từ khóa.")
            elif meta.contract_type == "OTHER":
                reasons.append("Mô hình không xếp được hợp đồng vào loại nào đã có Playbook.")
            elif meta.contract_type != guess.contract_type:
                reasons.append(
                    f"Mô hình và nhận diện theo tiêu đề không khớp "
                    f"(mô hình: {TYPE_NAMES[meta.contract_type]}; "
                    f"tiêu đề: {TYPE_NAMES[guess.contract_type]})."
                )
            ask_type = bool(reasons)
        ask_party = s.get("our_party") is None
        if ask_party:
            reasons.append("Chưa chọn bên mình đại diện (Bên A / Bên B).")
        if ask_type or ask_party:
            q = UserQuestion(
                text="Xác nhận thông tin hợp đồng trước khi rà soát",
                proposed=meta,
                ask_type=ask_type,
                ask_party=ask_party,
                reasons=reasons,
            )
            answer = interrupt(q)
            meta = (
                answer if isinstance(answer, ContractMeta) else ContractMeta.model_validate(answer)
            )
        ev.on_meta(meta)
        playbook, _rules = d.rules_for(meta.contract_type)
        return {"meta": meta, "playbook_version": playbook.version if playbook else 0}

    def rules(s: ReviewState) -> dict:
        ev.on_stage("Kiểm tra bằng luật cứng")
        _pb, rule_list = d.rules_for(s["meta"].contract_type)
        result = RuleEngine(rule_list).run(s["paragraphs"], s["clauses"], s["meta"])
        return {"findings": d.accept(result.findings), "missing": result.missing}

    async def missing(s: ReviewState) -> dict:
        found = s.get("missing", [])
        if not found or not s.get("host_ok") or not d.confirm_missing:
            return {}
        if await d.ensure_health() is None:
            return {}
        _pb, rule_list = d.rules_for(s["meta"].contract_type)
        by_category = {r.category: r for r in rule_list}
        candidates = [
            KnowledgeItem(
                "PLAYBOOK_RULE",
                by_category[m.category].id,
                by_category[m.category].ref_id,
                by_category[m.category].context_text(),
            ).to_context()
            for m in found
            if m.category in by_category and by_category[m.category].id is not None
        ]
        if not candidates:
            return {}
        outline = outline_clause(s["paragraphs"], s["clauses"])
        try:
            response = await d.infer(missing_request(s["meta"], outline, candidates))
            out = response.missing_output()
        except (HostUnauthorized, HostVersionMismatch):
            raise
        except (HostError, ValueError) as exc:
            msg = (
                f"Không xác nhận được điều khoản thiếu bằng máy chủ ({exc}); giữ kết quả luật cứng."
            )
            ev.on_warning(msg)
            return {"warnings": [msg]}
        confirmed = {_missing_code(m.category, by_category) for m in out.missing}
        # yêu cầu chỉ chở MAX_CONTEXT_ITEMS mục: mục chưa hỏi mô hình thì giữ kết quả luật cứng
        asked = {c.ref_id for c in candidates[:MAX_CONTEXT_ITEMS]}
        kept = [
            m
            for m in found
            if m.category in confirmed
            or m.category not in by_category
            or by_category[m.category].ref_id not in asked
        ]
        return {"missing": kept, **_model_info(response)}

    async def prepare(s: ReviewState) -> dict:
        if not s.get("host_ok") or not d.audit_clauses:
            return {}
        ev.on_stage("Chuẩn bị chỉ mục tri thức")
        _r, _v, warnings = await d.rag(s["meta"])
        for w in warnings:
            ev.on_warning(w)
        d.total = len(d.audit_clauses)
        ev.on_stage("Rà soát từng điều khoản")
        ev.on_progress(0, d.total, "")
        return {"warnings": warnings} if warnings else {}

    def fan_out(s: ReviewState):
        if not s.get("host_ok"):
            return "finalize"
        sends = [
            Send("audit_clause", {"clause_id": c.clause_id, "meta": s["meta"]})
            for c in d.audit_clauses
        ]
        return sends or "finalize"

    def finalize(s: ReviewState) -> dict:
        order = {p.paragraph_id: i for i, p in enumerate(s["paragraphs"])}
        playbook, _rules = d.rules_for(s["meta"].contract_type)
        result = ContractReviewResult(
            meta=s["meta"],
            findings=sort_findings(s.get("findings", []), order),
            missing=s.get("missing", []),
            model=s.get("model") or RULES_ONLY_MODEL,
            adapter_version=s.get("adapter_version"),
            prompt_version=s.get("prompt_version") or "-",
            playbook_version=s.get("playbook_version", playbook.version if playbook else 0),
            warnings=s.get("warnings", []),
        )
        return {"result": result}

    g = StateGraph(ReviewState)
    g.add_node("health", health)
    g.add_node("classify", classify)
    g.add_node("confirm", confirm)
    g.add_node("rules", rules)
    g.add_node("missing", missing)
    g.add_node("prepare", prepare)
    g.add_node("audit_clause", _clause_graph(d))
    g.add_node("finalize", finalize)
    g.add_edge(START, "health")
    g.add_edge("health", "classify")
    g.add_edge("classify", "confirm")
    g.add_edge("confirm", "rules")
    g.add_edge("rules", "missing")
    g.add_edge("missing", "prepare")
    g.add_conditional_edges("prepare", fan_out, ["audit_clause", "finalize"])
    g.add_edge("audit_clause", "finalize")
    g.add_edge("finalize", END)
    return g


# ====================================================================== điểm vào
class ReviewPipeline:
    def __init__(
        self,
        host: HostClient,
        playbooks: Sequence[Playbook],
        laws: Sequence[LawArticle],
        *,
        vectors: VectorStore | None = None,
        cache: ResponseCache | None = None,
        limit: int = 2,  # khớp OLLAMA_NUM_PARALLEL=2 trên máy chủ (kế hoạch, mục rủi ro VRAM)
        verifier: QuoteVerifier | None = None,
        confirm_missing: bool = True,
        # số điều luật ngoài bộ trích lục được thêm cho mỗi điều khoản; 0 = chỉ dùng bộ trích lục
        extra_laws: int = EXTRA_LAW_SLOTS,
    ):
        self.host = host
        self.playbooks = prompt_rules(list(playbooks))
        self.laws = list(laws)
        self.vectors = vectors
        self.cache = cache
        self.limit = limit
        self.verifier = verifier or QuoteVerifier()
        self.confirm_missing = confirm_missing
        self.extra_laws = extra_laws

    def _deps(self, events: PipelineEvents | None) -> _Deps:
        return _Deps(
            host=self.host,
            playbooks=self.playbooks,
            laws=self.laws,
            vectors=self.vectors,
            cache=self.cache,
            limit=self.limit,
            verifier=self.verifier,
            confirm_missing=self.confirm_missing,
            events=events or PipelineEvents(),
            extra_laws=self.extra_laws,
        )

    @staticmethod
    def _config(thread_id: str) -> dict:
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": 50}

    async def _drive(self, graph, payload: Any, config: dict, ask_user: AskUser | None):
        out = await graph.ainvoke(payload, config)
        while out.get("__interrupt__"):
            question = out["__interrupt__"][0].value
            if not isinstance(question, UserQuestion):
                question = UserQuestion.model_validate(question)
            answer = await ask_user(question) if ask_user else default_answer(question)
            out = await graph.ainvoke(Command(resume=answer), config)
        return out["result"]

    async def run(
        self,
        inp: PipelineInput,
        events: PipelineEvents | None = None,
        *,
        checkpointer: BaseCheckpointSaver | None = None,
        thread_id: str | None = None,
        ask_user: AskUser | None = None,
    ) -> ContractReviewResult:
        d = self._deps(events)
        d.load_document(inp.paragraphs, inp.clauses)
        graph = build_review_graph(d).compile(
            checkpointer=checkpointer or InMemorySaver(serde=make_serializer())
        )
        state: ReviewState = {
            "paragraphs": inp.paragraphs,
            "clauses": inp.clauses,
            "given_meta": inp.meta,
            # có meta: bên mình lấy từ meta, trừ khi our_party=None (người dùng chưa chọn bên)
            "our_party": (
                (inp.meta.our_party if inp.our_party is not None else None)
                if inp.meta
                else inp.our_party
            ),
            "findings": [],
            "warnings": [],
        }
        config = self._config(thread_id or f"review:{uuid.uuid4()}")
        return await self._drive(graph, state, config, ask_user)

    async def resume(
        self,
        thread_id: str,
        checkpointer: BaseCheckpointSaver,
        events: PipelineEvents | None = None,
        *,
        ask_user: AskUser | None = None,
        already: Sequence[RiskFinding] = (),
    ) -> ContractReviewResult:
        """Chạy tiếp một lần rà soát dở dang từ checkpoint.

        ``already``: phát hiện đã hiển thị/lưu từ lần chạy trước (để bỏ trùng và đánh số tiếp).
        """
        d = self._deps(events)
        graph = build_review_graph(d).compile(checkpointer=checkpointer)
        config = self._config(thread_id)
        snapshot = await graph.aget_state(config)
        values = snapshot.values
        if not values:
            raise KeyError(f"Không có checkpoint cho {thread_id}")
        d.load_document(values["paragraphs"], values["clauses"])
        d.merger.seed(list(already) or values.get("findings", []))
        if not snapshot.next:
            return values["result"]
        if values.get("meta") is not None:
            d.events.on_meta(values["meta"])
        pending = sum(1 for t in snapshot.tasks if t.name == "audit_clause")
        d.total = len(d.audit_clauses)
        d.done = d.total - pending if pending else 0
        if pending:
            d.events.on_stage("Rà soát từng điều khoản (chạy tiếp)")
            d.events.on_progress(d.done, d.total, "")
        return await self._drive(graph, None, config, ask_user)
