"""Relay TCP ở cổng vào: ``python -m cr_host.relay``.

Vì sao có: Docker không công bố được cổng của container chỉ nằm trong mạng ``internal``, mà
mạng thường thì có đường ra Internet. Nên gateway (nơi thấy nội dung điều khoản sau khi giải mã
TLS) chỉ nằm trong mạng internal, không có đường ra; relay này nằm ở mạng có cổng công bố và
chuyển nguyên từng byte tới gateway.

- Relay **không giải mã**: TLS (và mTLS) kết thúc ở gateway, relay chỉ thấy bản mã.
- Đích cố định từ biến môi trường, không đọc gì từ dữ liệu nhận được, nên không dùng làm proxy
  tới nơi khác được.
- Giới hạn số kết nối đồng thời và thời gian im lặng; log chỉ có số kết nối.

Biến môi trường: CR_RELAY_LISTEN (mặc định 0.0.0.0:8443), CR_RELAY_TARGET (gateway:8443),
CR_RELAY_MAX_CONN (64), CR_RELAY_IDLE (300 giây).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os

log = logging.getLogger("cr_host.relay")
CHUNK = 64 * 1024


def split_addr(value: str) -> tuple[str, int]:
    host, sep, port = value.rpartition(":")
    if not sep or not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError(f"Địa chỉ phải có dạng host:port, nhận {value!r}")
    return host.strip("[]"), int(port)


class Relay:
    def __init__(self, target: tuple[str, int], *, max_conn: int = 64, idle: float = 300.0):
        self.target = target
        self.idle = idle
        self.max_conn = max_conn
        self.active = 0
        self.refused = 0

    async def _pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                data = await asyncio.wait_for(reader.read(CHUNK), timeout=self.idle)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
        except (TimeoutError, ConnectionError, OSError):
            pass
        finally:
            with contextlib.suppress(OSError, RuntimeError):
                if writer.can_write_eof():
                    writer.write_eof()  # báo phía kia đã hết dữ liệu, vẫn đọc tiếp chiều ngược

    async def handle(self, c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter) -> None:
        if self.active >= self.max_conn:
            self.refused += 1
            c_writer.close()
            return
        self.active += 1
        u_writer = None
        try:
            try:
                u_reader, u_writer = await asyncio.wait_for(
                    asyncio.open_connection(*self.target), timeout=5
                )
            except (TimeoutError, OSError) as exc:
                log.warning("relay_upstream_unreachable error=%s", type(exc).__name__)
                return
            await asyncio.gather(self._pipe(c_reader, u_writer), self._pipe(u_reader, c_writer))
        finally:
            self.active -= 1
            for w in (c_writer, u_writer):
                if w is not None:
                    w.close()
                    with contextlib.suppress(OSError, ConnectionError):
                        await w.wait_closed()

    async def serve(self, listen: tuple[str, int]) -> asyncio.Server:
        return await asyncio.start_server(self.handle, *listen)


async def _amain() -> None:
    listen = split_addr(os.environ.get("CR_RELAY_LISTEN", "0.0.0.0:8443"))
    target = split_addr(os.environ.get("CR_RELAY_TARGET", "gateway:8443"))
    relay = Relay(
        target,
        max_conn=int(os.environ.get("CR_RELAY_MAX_CONN", "64")),
        idle=float(os.environ.get("CR_RELAY_IDLE", "300")),
    )
    server = await relay.serve(listen)
    log.info("relay %s:%s -> %s:%s", *listen, *target)
    async with server:
        await server.serve_forever()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_amain())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
