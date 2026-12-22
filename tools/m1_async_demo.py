"""Mini-lab M1: xử lý 10 "điều khoản" giả với asyncio.gather + Semaphore(3).

Chạy:  uv run python tools/m1_async_demo.py
Tiêu chí đạt: không lúc nào quá 3 tác vụ chạy cùng lúc; kết quả đúng thứ tự đầu vào.
"""

from __future__ import annotations

import asyncio
import random
import sys
import time

from cr_client.concurrency import ConcurrencyStats, bounded_gather
from cr_shared.schemas import ClauseItem


def fake_clauses(n: int = 10) -> list[ClauseItem]:
    return [
        ClauseItem(
            clause_id=f"c{i:02d}",
            title=f"Điều {i}",
            paragraph_ids=[f"p{i:04d}"],
            text=f"Nội dung giả của Điều {i}.",
        )
        for i in range(1, n + 1)
    ]


async def main() -> int:
    t0 = time.perf_counter()
    stats = ConcurrencyStats(limit=3)

    async def audit(clause: ClauseItem) -> str:
        delay = random.uniform(0.2, 0.6)
        print(
            f"{time.perf_counter() - t0:5.2f}s  bắt đầu {clause.clause_id}  "
            f"(đang chạy: {stats.in_flight})"
        )
        await asyncio.sleep(delay)
        return f"{clause.clause_id}: OK ({delay:.2f}s)"

    results = await bounded_gather(fake_clauses(), audit, limit=3, stats=stats)
    print("\nKết quả (đúng thứ tự đầu vào):")
    for r in results:
        print("  ", r)
    print(f"\nSố tác vụ đồng thời lớn nhất: {stats.peak} (giới hạn {stats.limit})")
    print(f"Tổng thời gian: {time.perf_counter() - t0:.2f}s")
    ok = stats.peak <= 3 and [r.split(":")[0] for r in results] == [
        f"c{i:02d}" for i in range(1, 11)
    ]
    print("ĐẠT" if ok else "KHÔNG ĐẠT")
    return 0 if ok else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main()))
