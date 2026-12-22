"""Lược đồ SQLite phía client (mục 3.3 kế hoạch bản 3). Mọi thay đổi phải kèm migration Alembic."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# Đặt tên ràng buộc cố định để Alembic so sánh/đổi được trên SQLite (batch mode).
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


class DocumentRow(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    file_name: Mapped[str] = mapped_column(String(260))
    file_hash: Mapped[str] = mapped_column(String(64), unique=True)
    stored_path: Mapped[str] = mapped_column(Text)  # bản sao trong thư mục dữ liệu ứng dụng
    parsed_json: Mapped[str] = mapped_column(Text)  # đoạn + điều khoản, để mở lại không cần file
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())


class PlaybookRow(Base):
    __tablename__ = "playbooks"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    contract_type: Mapped[str] = mapped_column(String(20), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())

    rules: Mapped[list[PlaybookRuleRow]] = relationship(
        back_populates="playbook", cascade="all, delete-orphan", order_by="PlaybookRuleRow.id"
    )


class PlaybookRuleRow(Base):
    __tablename__ = "playbook_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    playbook_id: Mapped[int] = mapped_column(ForeignKey("playbooks.id", ondelete="CASCADE"))
    category: Mapped[str] = mapped_column(String(50))
    rule_title: Mapped[str] = mapped_column(String(200))
    standard_position: Mapped[str] = mapped_column(Text)
    fallback_position: Mapped[str | None] = mapped_column(Text)
    severity_default: Mapped[str] = mapped_column(String(10))
    legal_basis: Mapped[str | None] = mapped_column(Text)
    check_type: Mapped[str] = mapped_column(String(10))
    params_json: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)

    playbook: Mapped[PlaybookRow] = relationship(back_populates="rules")


class LawArticleRow(Base):
    __tablename__ = "law_articles"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)
    law_name: Mapped[str] = mapped_column(String(200))
    article_no: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    text: Mapped[str] = mapped_column(Text)
    effective_from: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20))
    contract_types: Mapped[list] = mapped_column(JSON, default=list)
    source_url: Mapped[str | None] = mapped_column(Text)
    effective_to: Mapped[date | None] = mapped_column(Date)
    checked_on: Mapped[date | None] = mapped_column(Date)
    note: Mapped[str | None] = mapped_column(Text)
    amended_from: Mapped[date | None] = mapped_column(Date)


class KnowledgeEmbeddingRow(Base):
    """Vector của quy tắc/điều luật; tìm bằng vec_distance_cosine của sqlite-vec."""

    __tablename__ = "knowledge_embeddings"
    __table_args__ = (UniqueConstraint("kind", "item_id", "model", name="uq_embedding_item_model"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))  # PLAYBOOK_RULE | LAW_ARTICLE
    item_id: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(100))
    text_hash: Mapped[str] = mapped_column(String(64))  # đổi nội dung thì tính lại
    vector: Mapped[bytes] = mapped_column(LargeBinary)  # float32 little-endian


class ReviewSessionRow(Base):
    __tablename__ = "review_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    contract_type: Mapped[str | None] = mapped_column(String(20))
    is_commercial: Mapped[bool | None] = mapped_column(Boolean)
    our_party: Mapped[str | None] = mapped_column(String(10))
    playbook_id: Mapped[int | None] = mapped_column(ForeignKey("playbooks.id", ondelete="SET NULL"))
    playbook_version: Mapped[int | None] = mapped_column(Integer)
    backend: Mapped[str] = mapped_column(String(20))  # FAKE | HOST
    host_url: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(100))
    adapter_version: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str | None] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(12))  # RUNNING | COMPLETED | CANCELLED | FAILED
    risk_summary_json: Mapped[dict] = mapped_column(JSON, default=dict)
    missing_json: Mapped[list] = mapped_column(JSON, default=list)
    warnings_json: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)

    document: Mapped[DocumentRow] = relationship()
    findings: Mapped[list[RiskFindingRow]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="RiskFindingRow.id"
    )
    chat: Mapped[list[ChatMessageRow]] = relationship(
        cascade="all, delete-orphan", order_by="ChatMessageRow.id"
    )


class RiskFindingRow(Base):
    __tablename__ = "risk_findings"
    __table_args__ = (UniqueConstraint("session_id", "finding_id", name="uq_finding_session"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("review_sessions.id", ondelete="CASCADE"))
    finding_id: Mapped[str] = mapped_column(String(20))
    clause_id: Mapped[str] = mapped_column(String(20))
    paragraph_id: Mapped[str | None] = mapped_column(String(40))
    start_pos: Mapped[int | None] = mapped_column(Integer)
    end_pos: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10))
    category: Mapped[str] = mapped_column(String(50))
    rule_id: Mapped[int | None] = mapped_column(
        ForeignKey("playbook_rules.id", ondelete="SET NULL")
    )
    risk_level: Mapped[str] = mapped_column(String(10))
    exact_quote: Mapped[str] = mapped_column(Text)
    match_score: Mapped[float] = mapped_column(Float)
    explanation: Mapped[str] = mapped_column(Text)
    legal_basis: Mapped[str | None] = mapped_column(Text)
    suggested_text: Mapped[str | None] = mapped_column(Text)
    user_action: Mapped[str] = mapped_column(String(10), default="PENDING")
    final_text: Mapped[str | None] = mapped_column(Text)

    session: Mapped[ReviewSessionRow] = relationship(back_populates="findings")


class ChatMessageRow(Base):
    """Lịch sử hỏi đáp của một phiên (để hiển thị lại). Xóa cùng phiên."""

    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(
        ForeignKey("review_sessions.id", ondelete="CASCADE"), index=True
    )
    role: Mapped[str] = mapped_column(String(12))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    tool_name: Mapped[str | None] = mapped_column(String(40))
    tool_args_json: Mapped[dict | None] = mapped_column(JSON)  # trích dẫn của câu trả lời
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())


class LlmCacheRow(Base):
    """Kết quả suy luận theo khóa băm của yêu cầu: chạy lại cùng điều khoản không tốn GPU."""

    __tablename__ = "llm_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Phản hồi chứa trích dẫn nguyên văn hợp đồng: gắn với tài liệu để xóa theo tài liệu.
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    task: Mapped[str] = mapped_column(String(20))
    response_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.current_timestamp())


class AppSettingRow(Base):
    """Cài đặt không bí mật. Token truy cập host nằm trong kho bí mật của hệ điều hành (keyring)."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
