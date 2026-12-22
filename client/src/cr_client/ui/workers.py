"""Worker chạy trong QThread. Quy tắc: worker KHÔNG chạm vào widget; mọi cập nhật giao diện
đi qua signal (Qt tự chuyển sang luồng chính bằng queued connection).

Pipeline là coroutine nên mỗi worker chạy một vòng lặp asyncio riêng trong luồng của nó. Hủy từ
luồng chính bằng ``loop.call_soon_threadsafe(task.cancel)``: CancelledError lan xuống mọi yêu cầu
HTTP đang chờ, nên dừng gần như tức thì.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal, Slot

from ..ai_agent.checkpoint import open_checkpointer
from ..ai_agent.qa_agent import QAAgent, QAOutcome
from ..ai_agent.review_graph import (
    PipelineEvents,
    PipelineInput,
    ReviewPipeline,
    UserQuestion,
)
from ..ai_agent.tools import ToolContext


class AsyncWorker(QObject):
    """Chạy một coroutine trong luồng phụ; hủy được."""

    finished = Signal(object)  # kết quả
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, factory: Callable[[], Awaitable[Any]]):
        super().__init__()
        self._factory = factory
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._lock = threading.Lock()
        self._cancel_requested = False

    def cancel(self) -> None:
        """Gọi từ luồng chính."""
        with self._lock:
            self._cancel_requested = True
            if self._loop is not None and self._task is not None and not self._loop.is_closed():
                self._loop.call_soon_threadsafe(self._task.cancel)

    async def _main(self) -> Any:
        with self._lock:
            self._task = asyncio.current_task()
            if self._cancel_requested:
                self._task.cancel()
        return await self._factory()

    @Slot()
    def run(self) -> None:
        loop = asyncio.new_event_loop()
        with self._lock:
            self._loop = loop
        try:
            result = loop.run_until_complete(self._main())
        except asyncio.CancelledError:
            self.cancelled.emit()
        except Exception as exc:  # báo về luồng chính thay vì làm sập luồng phụ
            self.failed.emit(str(exc) or type(exc).__name__)
        else:
            self.finished.emit(result)
        finally:
            with self._lock:
                self._loop = None
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()


class PipelineWorker(AsyncWorker):
    """Chạy đồ thị rà soát. Khi đồ thị dừng để hỏi người dùng (interrupt), phát ``question``
    rồi chờ luồng chính gọi ``answer(meta)``; trong lúc chờ, luồng phụ không giữ GIL hay khóa nào.
    Có ``db_path`` thì trạng thái đồ thị được checkpoint vào app.db để chạy tiếp về sau."""

    stage = Signal(str)
    meta_ready = Signal(object)  # ContractMeta
    progress = Signal(int, int, str)
    findings_ready = Signal(object)  # list[RiskFinding]
    warning = Signal(str)
    question = Signal(object)  # UserQuestion

    def __init__(
        self,
        pipeline: ReviewPipeline,
        inp: PipelineInput | None = None,
        *,
        db_path: str | None = None,
        thread_id: str | None = None,
        resume: bool = False,
        already=(),
    ):
        self.pipeline = pipeline
        self.inp = inp
        self.db_path = db_path
        self.thread_id = thread_id
        self.resume = resume
        self.already = list(already)
        self._answer: asyncio.Future | None = None
        super().__init__(self._run)

    async def _ask(self, q: UserQuestion):
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        with self._lock:
            self._answer = fut
        self.question.emit(q)
        try:
            return await fut
        finally:
            with self._lock:
                self._answer = None

    def answer(self, meta) -> None:
        """Gọi từ luồng chính với ContractMeta người dùng đã xác nhận."""
        with self._lock:
            fut, loop = self._answer, self._loop
        if fut is not None and loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(meta))

    async def _run(self):
        events = PipelineEvents(
            on_stage=self.stage.emit,
            on_meta=self.meta_ready.emit,
            on_progress=self.progress.emit,
            on_findings=self.findings_ready.emit,
            on_warning=self.warning.emit,
        )
        try:
            if self.db_path is None:
                return await self.pipeline.run(self.inp, events, ask_user=self._ask)
            async with open_checkpointer(self.db_path) as cp:
                if self.resume:
                    return await self.pipeline.resume(
                        self.thread_id, cp, events, ask_user=self._ask, already=self.already
                    )
                return await self.pipeline.run(
                    self.inp, events, checkpointer=cp, thread_id=self.thread_id, ask_user=self._ask
                )
        finally:
            await self.pipeline.host.aclose()


class ChatWorker(AsyncWorker):
    """Một lượt hỏi đáp với agent (một câu hỏi, hoặc câu trả lời cho câu agent hỏi lại)."""

    findings_ready = Signal(object)  # đề xuất rủi ro mới từ reaudit_clause

    def __init__(self, host, ctx: ToolContext, db_path: str | None, thread_id: str, text: str):
        self.host = host
        self.ctx = ctx
        self.db_path = db_path
        self.thread_id = thread_id
        self.text = text
        super().__init__(self._run)
        ctx.on_new_findings = self.findings_ready.emit  # signal chỉ dùng được sau QObject.__init__

    async def _run(self) -> QAOutcome:
        try:
            if self.db_path is None:
                return await QAAgent(self.host, self.ctx, thread_id=self.thread_id).ask(self.text)
            async with open_checkpointer(self.db_path) as cp:
                agent = QAAgent(self.host, self.ctx, checkpointer=cp, thread_id=self.thread_id)
                return await agent.ask(self.text)  # tự hiểu là câu trả lời nếu agent đang chờ
        finally:
            await self.host.aclose()


def start_in_thread(worker: AsyncWorker, parent: QObject | None = None) -> QThread:
    """Chuyển worker sang một QThread mới và khởi động; luồng tự dọn khi worker kết thúc."""
    thread = QThread(parent)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    for sig in (worker.finished, worker.cancelled, worker.failed):
        sig.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    thread.start()
    return thread
