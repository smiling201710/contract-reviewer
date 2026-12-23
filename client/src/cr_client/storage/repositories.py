"""Repository: CRUD trên SQLite, trả về kiểu thuần (Pydantic) để tầng trên không phụ thuộc ORM."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

import sqlite_vec
from cr_shared.schemas import ClauseItem, MissingClause, Paragraph, RiskFinding, Span
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session, selectinload, sessionmaker

from ..knowledge import LawArticle, Playbook, PlaybookRule
from .models import (
    AppSettingRow,
    ChatMessageRow,
    DocumentRow,
    KnowledgeEmbeddingRow,
    LawArticleRow,
    LlmCacheRow,
    PlaybookRow,
    PlaybookRuleRow,
    ReviewSessionRow,
    RiskFindingRow,
)


def text_hash(text_: str) -> str:
    return hashlib.sha256(text_.encode("utf-8")).hexdigest()


# ====================================================================== tài liệu
@dataclass(frozen=True)
class StoredDocument:
    id: int
    file_name: str
    file_hash: str
    stored_path: str
    paragraphs: list[Paragraph]
    clauses: list[ClauseItem]
    warnings: list[str]


class DocumentRepo:
    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def upsert(
        self,
        file_name: str,
        file_hash: str,
        stored_path: str,
        paragraphs: Sequence[Paragraph],
        clauses: Sequence[ClauseItem],
        warnings: Sequence[str],
    ) -> int:
        payload = json.dumps(
            {
                "paragraphs": [p.model_dump() for p in paragraphs],
                "clauses": [c.model_dump() for c in clauses],
                "warnings": list(warnings),
            },
            ensure_ascii=False,
        )
        with self.sessions.begin() as s:
            row = s.scalar(select(DocumentRow).where(DocumentRow.file_hash == file_hash))
            if row is None:
                row = DocumentRow(
                    file_hash=file_hash,
                    file_name=file_name,
                    stored_path=stored_path,
                    parsed_json=payload,
                )
                s.add(row)
            else:  # cùng nội dung: cập nhật tên và kết quả đọc (parser có thể đã được cải tiến)
                row.file_name, row.stored_path, row.parsed_json = file_name, stored_path, payload
            s.flush()
            return row.id

    def delete_if_unused(self, document_id: int) -> str | None:
        """Xóa tài liệu khi không còn phiên nào dùng; trả đường dẫn bản sao để xóa tệp."""
        with self.sessions.begin() as s:
            used = s.scalar(
                select(func.count())
                .select_from(ReviewSessionRow)
                .where(ReviewSessionRow.document_id == document_id)
            )
            row = s.get(DocumentRow, document_id)
            if used or row is None:
                return None
            path = row.stored_path
            s.delete(row)
            return path

    def get(self, document_id: int) -> StoredDocument | None:
        with self.sessions() as s:
            row = s.get(DocumentRow, document_id)
            if row is None:
                return None
            data = json.loads(row.parsed_json)
            return StoredDocument(
                id=row.id,
                file_name=row.file_name,
                file_hash=row.file_hash,
                stored_path=row.stored_path,
                paragraphs=[Paragraph.model_validate(p) for p in data["paragraphs"]],
                clauses=[ClauseItem.model_validate(c) for c in data["clauses"]],
                warnings=data.get("warnings", []),
            )


# ====================================================================== playbook
def _rule_to_model(r: PlaybookRuleRow) -> PlaybookRule:
    return PlaybookRule(
        id=r.id,
        playbook_id=r.playbook_id,
        category=r.category,
        rule_title=r.rule_title,
        standard_position=r.standard_position,
        fallback_position=r.fallback_position,
        severity_default=r.severity_default,
        legal_basis=r.legal_basis,
        check_type=r.check_type,
        params=r.params_json or {},
        enabled=r.enabled,
    )


def _playbook_to_model(p: PlaybookRow) -> Playbook:
    return Playbook(
        id=p.id,
        name=p.name,
        contract_type=p.contract_type,
        version=p.version,
        description=p.description,
        rules=[_rule_to_model(r) for r in p.rules],
    )


_RULE_FIELDS = (
    "category",
    "rule_title",
    "standard_position",
    "fallback_position",
    "severity_default",
    "legal_basis",
    "check_type",
    "enabled",
)


class PlaybookRepo:
    """CRUD Playbook. Mọi thay đổi quy tắc tăng ``version`` của Playbook chứa nó."""

    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def count(self) -> int:
        with self.sessions() as s:
            return s.scalar(select(func.count()).select_from(PlaybookRow)) or 0

    def list(self) -> list[Playbook]:
        with self.sessions() as s:
            rows = s.scalars(
                select(PlaybookRow)
                .options(selectinload(PlaybookRow.rules))
                .order_by(PlaybookRow.id)
            )
            return [_playbook_to_model(p) for p in rows]

    def get(self, playbook_id: int) -> Playbook | None:
        with self.sessions() as s:
            row = s.get(PlaybookRow, playbook_id)
            return _playbook_to_model(row) if row else None

    def create(self, playbook: Playbook) -> Playbook:
        with self.sessions.begin() as s:
            row = PlaybookRow(
                name=playbook.name,
                contract_type=playbook.contract_type,
                version=playbook.version,
                description=playbook.description,
            )
            for r in playbook.rules:
                row.rules.append(self._new_rule_row(r))
            s.add(row)
            s.flush()
            return _playbook_to_model(row)

    @staticmethod
    def _new_rule_row(r: PlaybookRule) -> PlaybookRuleRow:
        return PlaybookRuleRow(**{f: getattr(r, f) for f in _RULE_FIELDS}, params_json=r.params)

    def _bump(self, s: Session, playbook_id: int) -> None:
        pb = s.get(PlaybookRow, playbook_id)
        pb.version += 1
        pb.updated_at = datetime.now()

    def add_rule(self, playbook_id: int, rule: PlaybookRule) -> PlaybookRule:
        with self.sessions.begin() as s:
            row = self._new_rule_row(rule)
            row.playbook_id = playbook_id
            s.add(row)
            self._bump(s, playbook_id)
            s.flush()
            return _rule_to_model(row)

    def update_rule(self, rule: PlaybookRule) -> PlaybookRule:
        if rule.id is None:
            raise ValueError("Quy tắc chưa có id")
        with self.sessions.begin() as s:
            row = s.get(PlaybookRuleRow, rule.id)
            if row is None:
                raise KeyError(rule.id)
            for f in _RULE_FIELDS:
                setattr(row, f, getattr(rule, f))
            row.params_json = rule.params
            self._bump(s, row.playbook_id)
            s.flush()
            return _rule_to_model(row)

    def delete_rule(self, rule_id: int) -> None:
        with self.sessions.begin() as s:
            row = s.get(PlaybookRuleRow, rule_id)
            if row is not None:
                self._bump(s, row.playbook_id)
                s.delete(row)

    def replace_all(self, playbooks: Iterable[Playbook]) -> list[Playbook]:
        """Nhập từ JSON: thay toàn bộ Playbook. Phiên bản mới = phiên bản cũ cùng tên + 1."""
        playbooks = list(playbooks)
        with self.sessions.begin() as s:
            old = {p.name: p.version for p in s.scalars(select(PlaybookRow))}
            s.execute(delete(PlaybookRow))
        out = []
        for pb in playbooks:
            version = old[pb.name] + 1 if pb.name in old else pb.version
            out.append(self.create(pb.model_copy(update={"version": version, "id": None})))
        return out


# ====================================================================== điều luật
class LawRepo:
    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def upsert_many(self, articles: Iterable[LawArticle]) -> int:
        n = 0
        with self.sessions.begin() as s:
            for a in articles:
                row = s.scalar(select(LawArticleRow).where(LawArticleRow.code == a.code))
                if row is None:
                    row = LawArticleRow(code=a.code)
                    s.add(row)
                row.law_name, row.article_no, row.title, row.text = (
                    a.law_name,
                    a.article_no,
                    a.title,
                    a.text,
                )
                row.effective_from, row.status = a.effective_from, a.status
                row.contract_types, row.source_url = list(a.contract_types), a.source_url
                row.effective_to, row.checked_on, row.note = a.effective_to, a.checked_on, a.note
                row.amended_from = a.amended_from
                n += 1
        return n

    def list(self) -> list[LawArticle]:
        with self.sessions() as s:
            return [
                LawArticle(
                    id=r.id,
                    code=r.code,
                    law_name=r.law_name,
                    article_no=r.article_no,
                    title=r.title,
                    text=r.text,
                    effective_from=r.effective_from,
                    status=r.status,
                    contract_types=r.contract_types or [],
                    source_url=r.source_url,
                    effective_to=r.effective_to,
                    checked_on=r.checked_on,
                    note=r.note,
                    amended_from=r.amended_from,
                )
                for r in s.scalars(select(LawArticleRow).order_by(LawArticleRow.id))
            ]


# ====================================================================== chỉ mục vector
class VectorIndex:
    """Vector của tri thức trong SQLite; truy vấn KNN bằng ``vec_distance_cosine`` (sqlite-vec).

    Bộ tri thức chỉ vài trăm mục nên quét toàn bảng (có lọc theo model) là đủ nhanh và cho
    phép lọc contract_type bằng SQL thường ở tầng trên.
    """

    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def stale_items(
        self, model: str, items: Sequence[tuple[str, int, str]]
    ) -> list[tuple[str, int, str]]:
        """Những (kind, item_id, text) chưa có vector cho ``model`` hoặc đã đổi nội dung."""
        with self.sessions() as s:
            have = {
                (r.kind, r.item_id): r.text_hash
                for r in s.scalars(
                    select(KnowledgeEmbeddingRow).where(KnowledgeEmbeddingRow.model == model)
                )
            }
        return [(k, i, t) for k, i, t in items if have.get((k, i)) != text_hash(t)]

    def put(self, model: str, entries: Iterable[tuple[str, int, str, Sequence[float]]]) -> None:
        with self.sessions.begin() as s:
            for kind, item_id, text_, vec in entries:
                row = s.scalar(
                    select(KnowledgeEmbeddingRow).where(
                        KnowledgeEmbeddingRow.kind == kind,
                        KnowledgeEmbeddingRow.item_id == item_id,
                        KnowledgeEmbeddingRow.model == model,
                    )
                )
                if row is None:
                    row = KnowledgeEmbeddingRow(kind=kind, item_id=item_id, model=model)
                    s.add(row)
                row.text_hash = text_hash(text_)
                row.vector = sqlite_vec.serialize_float32(list(vec))

    def search(
        self,
        model: str,
        query: Sequence[float],
        allowed: set[tuple[str, int]] | None = None,
        k: int = 6,
    ) -> list[tuple[str, int, float]]:
        """(kind, item_id, độ tương đồng cosine) giảm dần; ``allowed`` lọc theo loại hợp đồng."""
        q = sqlite_vec.serialize_float32(list(query))
        sql = text(
            "SELECT kind, item_id, vec_distance_cosine(vector, :q) AS d "
            "FROM knowledge_embeddings WHERE model = :m ORDER BY d"
        )
        out = []
        with self.sessions() as s:
            for kind, item_id, d in s.execute(sql, {"q": q, "m": model}):
                if allowed is None or (kind, item_id) in allowed:
                    out.append((kind, item_id, 1.0 - d))
                    if len(out) == k:
                        break
        return out


# ====================================================================== phiên rà soát
@dataclass(frozen=True)
class SessionSummary:
    id: int
    document_id: int
    file_name: str
    contract_type: str | None
    status: str
    created_at: datetime
    counts: dict[str, int]
    backend: str
    reviewed: int = 0  # số rủi ro người dùng đã chấp nhận, sửa hoặc bỏ qua


@dataclass(frozen=True)
class StoredSession:
    id: int
    document_id: int
    contract_type: str | None
    is_commercial: bool | None
    our_party: str | None
    status: str
    findings: list[RiskFinding]
    missing: list[MissingClause]
    warnings: list[str]
    model: str | None
    backend: str


def _finding_to_row(session_id: int, f: RiskFinding) -> RiskFindingRow:
    return RiskFindingRow(
        session_id=session_id,
        finding_id=f.finding_id,
        clause_id=f.clause_id,
        paragraph_id=f.span.paragraph_id if f.span else None,
        start_pos=f.span.start if f.span else None,
        end_pos=f.span.end if f.span else None,
        source=f.source,
        category=f.category,
        rule_id=f.rule_id,
        risk_level=f.risk_level,
        exact_quote=f.exact_quote,
        match_score=f.match_score,
        explanation=f.explanation,
        legal_basis=f.legal_basis,
        suggested_text=f.suggested_text,
        user_action=f.user_action,
        final_text=f.final_text,
    )


def _row_to_finding(r: RiskFindingRow) -> RiskFinding:
    span = None
    if r.paragraph_id is not None and r.start_pos is not None and r.end_pos is not None:
        span = Span(paragraph_id=r.paragraph_id, start=r.start_pos, end=r.end_pos)
    return RiskFinding(
        finding_id=r.finding_id,
        clause_id=r.clause_id,
        source=r.source,
        risk_level=r.risk_level,
        category=r.category,
        rule_id=r.rule_id,
        exact_quote=r.exact_quote,
        span=span,
        match_score=r.match_score,
        explanation=r.explanation,
        legal_basis=r.legal_basis,
        suggested_text=r.suggested_text,
        user_action=r.user_action,
        final_text=r.final_text,
    )


class SessionRepo:
    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def start(self, document_id: int, backend: str, host_url: str | None = None) -> int:
        with self.sessions.begin() as s:
            row = ReviewSessionRow(
                document_id=document_id,
                backend=backend,
                host_url=host_url,
                status="RUNNING",
                risk_summary_json={},
                missing_json=[],
                warnings_json=[],
            )
            s.add(row)
            s.flush()
            return row.id

    def set_meta(
        self,
        session_id: int,
        contract_type: str,
        is_commercial: bool,
        our_party: str,
        playbook_id: int | None,
        playbook_version: int | None,
    ) -> None:
        with self.sessions.begin() as s:
            row = s.get(ReviewSessionRow, session_id)
            row.contract_type, row.is_commercial, row.our_party = (
                contract_type,
                is_commercial,
                our_party,
            )
            row.playbook_id, row.playbook_version = playbook_id, playbook_version

    def add_findings(self, session_id: int, findings: Iterable[RiskFinding]) -> None:
        with self.sessions.begin() as s:
            for f in findings:
                s.add(_finding_to_row(session_id, f))

    def upsert_findings(self, session_id: int, findings: Iterable[RiskFinding]) -> None:
        """Thêm phát hiện; mã đã có (vừa gộp thêm bản trùng) thì chỉ cập nhật mức và căn cứ."""
        with self.sessions.begin() as s:
            for f in findings:
                row = s.scalar(
                    select(RiskFindingRow).where(
                        RiskFindingRow.session_id == session_id,
                        RiskFindingRow.finding_id == f.finding_id,
                    )
                )
                if row is None:
                    s.add(_finding_to_row(session_id, f))
                else:
                    row.risk_level, row.legal_basis = f.risk_level, f.legal_basis

    def update_action(
        self, session_id: int, finding_id: str, action: str, final_text: str | None
    ) -> None:
        with self.sessions.begin() as s:
            row = s.scalar(
                select(RiskFindingRow).where(
                    RiskFindingRow.session_id == session_id, RiskFindingRow.finding_id == finding_id
                )
            )
            if row is None:
                raise KeyError(finding_id)
            row.user_action, row.final_text = action, final_text

    def finish(
        self,
        session_id: int,
        status: str,
        *,
        missing: Sequence[MissingClause] = (),
        warnings: Sequence[str] = (),
        model: str | None = None,
        adapter_version: str | None = None,
        prompt_version: str | None = None,
        error: str | None = None,
    ) -> None:
        with self.sessions.begin() as s:
            row = s.get(ReviewSessionRow, session_id)
            counts = {"HIGH": 0, "MEDIUM": 0, "LOW": 0}
            for lv in s.scalars(
                select(RiskFindingRow.risk_level).where(RiskFindingRow.session_id == session_id)
            ):
                counts[lv] += 1
            row.status, row.error = status, error
            row.risk_summary_json = counts
            row.missing_json = [m.model_dump() for m in missing]
            row.warnings_json = list(warnings)
            row.model, row.adapter_version, row.prompt_version = (
                model,
                adapter_version,
                prompt_version,
            )
            row.finished_at = datetime.now()

    def list(self, limit: int = 200) -> list[SessionSummary]:
        with self.sessions() as s:
            rows = s.scalars(
                select(ReviewSessionRow)
                .options(selectinload(ReviewSessionRow.document))
                .order_by(ReviewSessionRow.id.desc())
                .limit(limit)
            )
            reviewed = dict(
                s.execute(
                    select(RiskFindingRow.session_id, func.count())
                    .where(RiskFindingRow.user_action != "PENDING")
                    .group_by(RiskFindingRow.session_id)
                ).all()
            )
            return [
                SessionSummary(
                    id=r.id,
                    document_id=r.document_id,
                    file_name=r.document.file_name,
                    contract_type=r.contract_type,
                    status=r.status,
                    created_at=r.created_at,
                    counts=dict(r.risk_summary_json or {}),
                    backend=r.backend,
                    reviewed=reviewed.get(r.id, 0),
                )
                for r in rows
            ]

    def get(self, session_id: int) -> StoredSession | None:
        with self.sessions() as s:
            r = s.get(ReviewSessionRow, session_id)
            if r is None:
                return None
            return StoredSession(
                id=r.id,
                document_id=r.document_id,
                contract_type=r.contract_type,
                is_commercial=r.is_commercial,
                our_party=r.our_party,
                status=r.status,
                findings=[_row_to_finding(x) for x in r.findings],
                missing=[MissingClause.model_validate(m) for m in r.missing_json or []],
                warnings=list(r.warnings_json or []),
                model=r.model,
                backend=r.backend,
            )

    def delete(self, session_id: int) -> int | None:
        """Xóa phiên cùng rủi ro và hội thoại của nó; trả document_id."""
        with self.sessions.begin() as s:
            row = s.get(ReviewSessionRow, session_id)
            if row is None:
                return None
            document_id = row.document_id
            s.delete(row)
            return document_id

    def reopen(self, session_id: int) -> None:
        """Chạy tiếp phiên dừng giữa chừng: trở lại RUNNING (bị tắt lần nữa thì lại FAILED)."""
        with self.sessions.begin() as s:
            row = s.get(ReviewSessionRow, session_id)
            if row is not None:
                row.status, row.error, row.finished_at = "RUNNING", None, None

    def mark_interrupted(self) -> int:
        """Phiên RUNNING còn sót do ứng dụng bị tắt đột ngột -> FAILED."""
        with self.sessions.begin() as s:
            rows = list(
                s.scalars(select(ReviewSessionRow).where(ReviewSessionRow.status == "RUNNING"))
            )
            for r in rows:
                r.status, r.error = "FAILED", "Ứng dụng đóng khi đang phân tích."
            return len(rows)


# ====================================================================== hỏi đáp
@dataclass(frozen=True)
class StoredChatMessage:
    role: str
    content: str
    citations: list[dict]
    created_at: datetime


class ChatRepo:
    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def add(
        self, session_id: int, role: str, content: str, citations: list[dict] | None = None
    ) -> None:
        with self.sessions.begin() as s:
            s.add(
                ChatMessageRow(
                    session_id=session_id,
                    role=role,
                    content=content,
                    tool_name=None,
                    tool_args_json={"citations": citations} if citations else None,
                )
            )

    def list(self, session_id: int) -> list[StoredChatMessage]:
        with self.sessions() as s:
            rows = s.scalars(
                select(ChatMessageRow)
                .where(ChatMessageRow.session_id == session_id)
                .order_by(ChatMessageRow.id)
            )
            return [
                StoredChatMessage(
                    role=r.role,
                    content=r.content,
                    citations=list((r.tool_args_json or {}).get("citations", [])),
                    created_at=r.created_at,
                )
                for r in rows
            ]


# ====================================================================== cache và cài đặt
class CacheRepo:
    def __init__(self, sessions: sessionmaker[Session], document_id: int | None = None):
        self.sessions = sessions
        self.document_id = document_id

    def for_document(self, document_id: int | None) -> CacheRepo:
        """Bộ đệm gắn với một tài liệu: xóa tài liệu thì các phản hồi đã lưu bị xóa theo."""
        return CacheRepo(self.sessions, document_id)

    def get(self, key: str) -> str | None:
        with self.sessions() as s:
            row = s.get(LlmCacheRow, key)
            return row.response_json if row else None

    def put(self, key: str, task: str, response_json: str) -> None:
        with self.sessions.begin() as s:
            row = s.get(LlmCacheRow, key)
            if row is None:
                s.add(
                    LlmCacheRow(
                        key=key,
                        task=task,
                        response_json=response_json,
                        document_id=self.document_id,
                    )
                )
            else:
                row.response_json = response_json

    def clear(self) -> int:
        with self.sessions.begin() as s:
            return s.execute(delete(LlmCacheRow)).rowcount


class SettingsRepo:
    def __init__(self, sessions: sessionmaker[Session]):
        self.sessions = sessions

    def get(self, key: str, default: str | None = None) -> str | None:
        with self.sessions() as s:
            row = s.get(AppSettingRow, key)
            return row.value if row else default

    def set(self, key: str, value: str) -> None:
        with self.sessions.begin() as s:
            row = s.get(AppSettingRow, key)
            if row is None:
                s.add(AppSettingRow(key=key, value=value))
            else:
                row.value = value
