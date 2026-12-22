"""Chạy nhiều tác vụ bất đồng bộ với giới hạn số tác vụ đồng thời.

Dùng cho việc gửi nhiều điều khoản tới máy chủ suy luận: máy chủ chỉ phục vụ song song
``OLLAMA_NUM_PARALLEL`` yêu cầu, nên client giới hạn bằng ``asyncio.Semaphore`` cùng giá trị.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import TypeVar

T = TypeVar("T")
R = TypeVar("R")


@dataclass
class ConcurrencyStats:
    """Số liệu để kiểm chứng giới hạn: số tác vụ chạy cùng lúc lớn nhất và thứ tự bắt đầu."""

    limit: int
    in_flight: int = 0
    peak: int = 0
    started: list[int] = field(default_factory=list)
    finished: list[int] = field(default_factory=list)


async def bounded_gather(
    items: Sequence[T],
    worker: Callable[[T], Awaitable[R]],
    limit: int,
    stats: ConcurrencyStats | None = None,
) -> list[R]:
    """Chạy ``worker(item)`` cho mọi item, tối đa ``limit`` tác vụ cùng lúc.

    Kết quả trả về theo **đúng thứ tự đầu vào** (như ``asyncio.gather``). Nếu một tác vụ lỗi,
    các tác vụ còn lại bị hủy và lỗi được ném lại. Hủy coroutine gọi hàm này cũng hủy mọi
    tác vụ con.
    """
    if limit < 1:
        raise ValueError("limit phải >= 1")
    sem = asyncio.Semaphore(limit)
    st = stats if stats is not None else ConcurrencyStats(limit=limit)

    async def run_one(index: int, item: T) -> R:
        async with sem:
            st.in_flight += 1
            st.peak = max(st.peak, st.in_flight)
            st.started.append(index)
            try:
                return await worker(item)
            finally:
                st.in_flight -= 1
                st.finished.append(index)

    tasks = [asyncio.create_task(run_one(i, it)) for i, it in enumerate(items)]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
