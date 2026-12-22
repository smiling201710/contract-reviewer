"""Checkpointer SQLite của LangGraph: tệp ``checkpoints.db`` cạnh ``app.db`` trong thư mục dữ liệu.

Tách tệp riêng vì checkpointer ghi bằng kết nối aiosqlite (luồng riêng) trong khi các node ghi
cache/kết quả bằng SQLAlchemy đồng bộ; chung một tệp thì hai bên có thể chờ khóa ghi của nhau.

- Mỗi phiên rà soát có hai thread: ``review:<id>`` (đồ thị rà soát) và ``qa:<id>`` (agent hỏi đáp).
  Checkpoint chứa nội dung điều khoản nên chỉ nằm trên máy người dùng và bị xóa cùng phiên.
- Giải tuần tự hóa chỉ chấp nhận đúng các kiểu của ứng dụng (allowlist): ai sửa được tệp
  checkpoint cũng không khiến ứng dụng dựng đối tượng tùy ý khi đọc lại.
- ``secure_delete``: dữ liệu bị xóa được ghi đè bằng 0, không còn nằm trong trang trống của tệp.
"""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite
from cr_shared.schemas import (
    ChatMessage,
    ClauseItem,
    ContractMeta,
    ContractReviewResult,
    LLMFinding,
    MissingClause,
    Paragraph,
    RiskFinding,
    Span,
    ToolCall,
)
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

CHECKPOINT_DB = "checkpoints.db"
CHECKPOINT_TABLES = ("checkpoints", "writes")

ALLOWED_TYPES: tuple[type, ...] = (
    ChatMessage,
    ClauseItem,
    ContractMeta,
    ContractReviewResult,
    LLMFinding,
    MissingClause,
    Paragraph,
    RiskFinding,
    Span,
    ToolCall,
)


def review_thread(session_id: int | str) -> str:
    return f"review:{session_id}"


def qa_thread(session_id: int | str) -> str:
    return f"qa:{session_id}"


def make_serializer() -> JsonPlusSerializer:
    from .qa_agent import Citation, QAAnswer  # tránh import vòng
    from .review_graph import UserQuestion

    return JsonPlusSerializer(
        allowed_msgpack_modules=[*ALLOWED_TYPES, Citation, QAAnswer, UserQuestion]
    )


@asynccontextmanager
async def open_checkpointer(db_path: str | Path) -> AsyncIterator[AsyncSqliteSaver]:
    conn = await aiosqlite.connect(str(db_path))
    try:
        await conn.execute("PRAGMA busy_timeout=5000")
        await conn.execute("PRAGMA secure_delete=ON")
        saver = AsyncSqliteSaver(conn, serde=make_serializer())
        await saver.setup()
        yield saver
    finally:
        await conn.close()


def _has_tables(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?, ?)", CHECKPOINT_TABLES
    ).fetchall()
    return len(rows) == len(CHECKPOINT_TABLES)


def has_checkpoint(db_path: str | Path, thread_id: str) -> bool:
    if not Path(db_path).exists():
        return False
    with sqlite3.connect(db_path) as conn:
        if not _has_tables(conn):
            return False
        row = conn.execute(
            "SELECT 1 FROM checkpoints WHERE thread_id = ? LIMIT 1", (thread_id,)
        ).fetchone()
        return row is not None


def delete_threads(db_path: str | Path, thread_ids: list[str]) -> None:
    """Xóa checkpoint của các thread (đồng bộ, dùng khi xóa phiên hoặc rà soát xong)."""
    if not Path(db_path).exists():
        return
    conn = sqlite3.connect(db_path, timeout=5)
    try:
        conn.execute("PRAGMA secure_delete=ON")
        if not _has_tables(conn):
            return
        with conn:
            for t in thread_ids:
                conn.execute("DELETE FROM checkpoints WHERE thread_id = ?", (t,))
                conn.execute("DELETE FROM writes WHERE thread_id = ?", (t,))
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
