import asyncio
import time

import pytest
from cr_client.concurrency import ConcurrencyStats, bounded_gather


def run(coro):
    return asyncio.run(coro)


def test_limit_and_order():
    stats = ConcurrencyStats(limit=3)

    async def work(i: int) -> int:
        await asyncio.sleep(0.05 if i % 2 else 0.02)
        return i * 10

    t0 = time.perf_counter()
    result = run(bounded_gather(list(range(10)), work, limit=3, stats=stats))
    elapsed = time.perf_counter() - t0
    assert result == [i * 10 for i in range(10)]  # đúng thứ tự đầu vào
    assert stats.peak == 3  # đạt nhưng không vượt giới hạn
    assert sorted(stats.finished) == list(range(10))
    assert elapsed < 10 * 0.05  # thực sự chạy song song


def test_error_cancels_others():
    started: list[int] = []

    async def work(i: int) -> int:
        started.append(i)
        if i == 1:
            raise RuntimeError("máy chủ lỗi")
        await asyncio.sleep(1)
        return i

    with pytest.raises(RuntimeError):
        run(bounded_gather(list(range(6)), work, limit=2))
    assert len(started) < 6  # không chờ hết các tác vụ còn lại


def test_outer_cancel_propagates():
    async def scenario():
        async def work(i: int) -> int:
            await asyncio.sleep(10)
            return i

        task = asyncio.create_task(bounded_gather(list(range(5)), work, limit=2))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    t0 = time.perf_counter()
    run(scenario())
    assert time.perf_counter() - t0 < 1


def test_invalid_limit():
    async def work(i):
        return i

    with pytest.raises(ValueError):
        run(bounded_gather([1], work, limit=0))
