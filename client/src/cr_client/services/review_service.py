"""Tầng dịch vụ: điểm duy nhất mà giao diện gọi tới.

UI không gọi lxml, SQL hay mô hình trực tiếp.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from cr_shared.schemas import ClauseItem, ContractMeta, MissingClause, Paragraph, RiskFinding

from ..ai_agent.checkpoint import delete_threads, has_checkpoint, qa_thread, review_thread
from ..ai_agent.qa_agent import QAAnswer
from ..ai_agent.review_graph import ReviewPipeline
from ..ai_agent.tools import ToolContext
from ..document_engine import ParsedDocument, export_findings, parse_docx, segment
from ..storage.repositories import SessionSummary, StoredChatMessage, StoredSession
from ..storage.store import Storage


@dataclass
class LoadedDocument:
    parsed: ParsedDocument
    clauses: list[ClauseItem]
    document_id: int | None = None
    display_name: str | None = None

    @property
    def path(self) -> Path:
        return self.parsed.path

    @property
    def name(self) -> str:
        return self.display_name or self.parsed.path.name

    @property
    def paragraphs(self) -> list[Paragraph]:
        return self.parsed.paragraphs

    @property
    def warnings(self) -> list[str]:
        return self.parsed.warnings

    def clause_titles(self) -> dict[str, str]:
        """Mã điều khoản → tiêu đề để hiện cho người dùng."""
        return {
            c.clause_id: "Phần mở đầu" if c.clause_id == "c00" else (c.title or c.clause_id)
            for c in self.clauses
        }

    def heading_ids(self) -> set[str]:
        """Đoạn tiêu đề của từng điều khoản (không tính phần mở đầu)."""
        return {c.paragraph_ids[0] for c in self.clauses if c.clause_id != "c00"}


class ReviewService:
    SUPPORTED = (".docx",)

    def __init__(self, storage: Storage | None = None, settings=None):
        self.storage = storage
        self.settings = settings  # SettingsService; None = chỉ đọc/xuất tài liệu (không lưu)

    # ------------------------------------------------------------------ tài liệu
    def load_document(self, path: str | Path) -> LoadedDocument:
        parsed = parse_docx(path)
        doc = LoadedDocument(parsed=parsed, clauses=segment(parsed.paragraphs))
        if self.storage is not None:
            stored = self.storage.store_copy(parsed.path, parsed.file_hash)
            doc.document_id = self.storage.documents.upsert(
                parsed.path.name,
                parsed.file_hash,
                str(stored),
                parsed.paragraphs,
                doc.clauses,
                parsed.warnings,
            )
        return doc

    def default_export_path(self, doc: LoadedDocument) -> Path:
        folder = doc.path.parent
        if self.storage is not None and self.storage.documents_dir in doc.path.parents:
            folder = (
                Path.home() / "Documents"
            )  # đang mở bản sao nội bộ: không xuất vào thư mục dữ liệu
        return folder / f"{Path(doc.name).stem}_ra_soat.docx"

    def export_word(
        self,
        doc: LoadedDocument,
        findings: Iterable[RiskFinding],
        output: str | Path,
        *,
        missing: Iterable[MissingClause] = (),
        category_names: Mapping[str, str] | None = None,
    ) -> int:
        return export_findings(
            doc.path, findings, output, missing=missing, category_names=category_names
        )

    # ------------------------------------------------------------------ phân tích
    def make_pipeline(self, doc: LoadedDocument | None = None) -> ReviewPipeline:
        if self.storage is None or self.settings is None:
            raise RuntimeError("ReviewService chưa được nối với kho dữ liệu và cài đặt")
        conf = self.settings.load()
        host = self.settings.make_host(conf)
        return ReviewPipeline(
            host,
            self.storage.playbooks.list(),
            self.storage.laws.list(),
            vectors=self.storage.vectors,
            cache=self.storage.cache.for_document(doc.document_id if doc else None),
            limit=conf.concurrency,
        )

    @property
    def checkpoint_db(self) -> Path | None:
        """Tệp SQLite chứa checkpoint của LangGraph (checkpoints.db cạnh app.db)."""
        return self.storage.checkpoint_path if self.storage is not None else None

    def can_resume(self, session_id: int | None) -> bool:
        """Phiên dừng giữa chừng (tắt ứng dụng, hủy, lỗi) mà còn checkpoint thì chạy tiếp được."""
        if self.storage is None or session_id is None:
            return False
        sess = self.storage.sessions.get(session_id)
        if sess is None or sess.status == "COMPLETED":
            return False
        return has_checkpoint(self.storage.checkpoint_path, review_thread(session_id))

    # ---------------------------------------------------------- hỏi đáp (F24)
    def make_host(self):
        if self.settings is None:
            raise RuntimeError("ReviewService chưa được nối với cài đặt")
        return self.settings.make_host(self.settings.load())

    def qa_context(
        self,
        doc: LoadedDocument,
        meta: ContractMeta,
        findings,
        on_new_findings,
        host,
    ) -> ToolContext:
        if self.storage is None:
            raise RuntimeError("Không có kho dữ liệu")
        return ToolContext(
            paragraphs=doc.paragraphs,
            clauses=doc.clauses,
            meta=meta,
            findings=findings,
            playbooks=self.storage.playbooks.list(),
            laws=self.storage.laws.list(),
            host=host,
            on_new_findings=on_new_findings,
            full_context=self.settings is None or self.settings.load().qa_full_context,
        )

    def record_chat(
        self, session_id: int | None, role: str, content: str, answer: QAAnswer | None = None
    ) -> None:
        if self.storage is None or session_id is None:
            return
        citations = [c.model_dump(mode="json") for c in answer.citations] if answer else None
        if answer is not None and answer.partial:  # mở lại phiên vẫn thấy lời cảnh báo
            content += f"\n\n⚠ Trợ lý chưa đọc hết phần liên quan: {'; '.join(answer.partial)}."
        self.storage.chat.add(session_id, role, content, citations)

    def chat_history(self, session_id: int | None) -> list[StoredChatMessage]:
        if self.storage is None or session_id is None:
            return []
        return self.storage.chat.list(session_id)

    # ---------------------------------------------------------- phiên (lưu ngay xuống SQLite)
    def start_session(self, doc: LoadedDocument, backend: str, host_url: str | None) -> int | None:
        if self.storage is None or doc.document_id is None:
            return None
        return self.storage.sessions.start(doc.document_id, backend, host_url)

    def reopen_session(self, session_id: int | None) -> None:
        if self.storage is not None and session_id is not None:
            self.storage.sessions.reopen(session_id)

    def record_meta(self, session_id: int | None, meta: ContractMeta) -> None:
        if self.storage is None or session_id is None:
            return
        playbooks = self.storage.playbooks.list()
        specific = next((p for p in playbooks if p.contract_type == meta.contract_type), None)
        general = next((p for p in playbooks if p.contract_type == "OTHER"), None)
        pb = specific or general
        self.storage.sessions.set_meta(
            session_id,
            meta.contract_type,
            meta.is_commercial,
            meta.our_party,
            pb.id if pb else None,
            pb.version if pb else None,
        )

    def record_findings(self, session_id: int | None, findings: list[RiskFinding]) -> None:
        if self.storage is not None and session_id is not None and findings:
            self.storage.sessions.upsert_findings(session_id, findings)

    def record_action(self, session_id: int | None, finding: RiskFinding) -> None:
        if self.storage is not None and session_id is not None:
            self.storage.sessions.update_action(
                session_id, finding.finding_id, finding.user_action, finding.final_text
            )

    def finish_session(
        self,
        session_id: int | None,
        status: str,
        *,
        missing: Sequence[MissingClause] = (),
        warnings: Sequence[str] = (),
        model: str | None = None,
        adapter_version: str | None = None,
        prompt_version: str | None = None,
        error: str | None = None,
    ) -> None:
        if self.storage is not None and session_id is not None:
            if status == "COMPLETED":  # xong thì không cần trạng thái đồ thị rà soát nữa
                delete_threads(self.storage.checkpoint_path, [review_thread(session_id)])
            self.storage.sessions.finish(
                session_id,
                status,
                missing=missing,
                warnings=warnings,
                model=model,
                adapter_version=adapter_version,
                prompt_version=prompt_version,
                error=error,
            )

    # ------------------------------------------------------------------ lịch sử (F14)
    def history(self) -> list[SessionSummary]:
        return self.storage.sessions.list() if self.storage is not None else []

    def delete_session(self, session_id: int) -> None:
        if self.storage is not None:
            self.storage.delete_session(session_id)

    @staticmethod
    def threads(session_id: int) -> tuple[str, str]:
        return review_thread(session_id), qa_thread(session_id)

    def open_session(self, session_id: int) -> tuple[LoadedDocument, StoredSession]:
        """Mở lại phiên cũ từ dữ liệu đã lưu — không cần tệp gốc."""
        if self.storage is None:
            raise RuntimeError("Không có kho dữ liệu")
        sess = self.storage.sessions.get(session_id)
        if sess is None:
            raise KeyError(session_id)
        stored = self.storage.documents.get(sess.document_id)
        parsed = ParsedDocument(
            path=Path(stored.stored_path),
            file_hash=stored.file_hash,
            paragraphs=stored.paragraphs,
            warnings=stored.warnings,
        )
        doc = LoadedDocument(
            parsed=parsed,
            clauses=stored.clauses,
            document_id=stored.id,
            display_name=stored.file_name,
        )
        return doc, sess
