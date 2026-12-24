"""Máy chủ suy luận giả chạy qua HTTP thật (API v1), cho kiểm thử tích hợp và demo chế độ "Máy chủ".

    uv run python tools/fake_host_server.py --port 8765 --token dev-token

Chỉ nghe trên 127.0.0.1, không ghi nội dung yêu cầu ra log (giống yêu cầu F26 của gateway thật).
Logic trả lời lấy từ FakeHostClient — KHÔNG có mô hình.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from cr_client.ai_agent.fake_host import FakeHostClient
from cr_shared.schemas import API_VERSION, ChatRequest, EmbedRequest, InferRequest
from pydantic import ValidationError


class FakeHostServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        port: int = 0,
        token: str = "dev-token",
        busy_first: int = 0,
        rogue_tool: str | None = None,
        token_expires: str | None = None,
        **fake_kwargs,
    ):
        super().__init__(("127.0.0.1", port), _Handler)
        self.token = token
        self.busy_left = (
            busy_first  # trả 503 BUSY cho N yêu cầu infer đầu tiên (thử cơ chế thử lại)
        )
        self.fake = FakeHostClient(**fake_kwargs)
        # Mô phỏng mô hình bị chèn lệnh (prompt injection): trả tên công cụ ngoài danh sách.
        self.rogue_tool = rogue_tool
        self.token_expires = token_expires  # giá trị header X-Token-Expires của /v1/health
        self.lock = threading.Lock()
        self.request_count = 0
        self.seen_headers: list[dict[str, str]] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.serve_forever, daemon=True)
        t.start()
        return t


class _Handler(BaseHTTPRequestHandler):
    server: FakeHostServer

    def log_message(self, *args) -> None:  # không ghi log nội dung
        return

    def _send(self, status: int, body: dict, headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _error(self, status: int, code: str, message: str) -> None:
        self._send(status, {"code": code, "message": message})

    def _authorized(self) -> bool:
        with self.server.lock:
            self.server.request_count += 1
            self.server.seen_headers.append({k: v for k, v in self.headers.items()})
        if self.headers.get("Authorization") != f"Bearer {self.server.token}":
            self._error(401, "UNAUTHORIZED", "Token không hợp lệ")
            return False
        return True

    def _body(self) -> dict | None:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            self._error(413, "TOO_LARGE", "Yêu cầu quá lớn")
            return None
        try:
            return json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._error(400, "TOO_LARGE", "JSON không hợp lệ")
            return None

    def do_GET(self) -> None:
        if not self._authorized():
            return
        if self.path != "/v1/health":
            self._send(404, {"detail": "not found"})
            return
        exp = self.server.token_expires
        headers = {"X-Token-Expires": exp} if exp else None
        self._send(200, asyncio.run(self.server.fake.health()).model_dump(), headers)

    def do_POST(self) -> None:
        if not self._authorized():
            return
        body = self._body()
        if body is None:
            return
        if body.get("api_version") != API_VERSION:
            self._error(409, "API_VERSION_MISMATCH", f"Máy chủ chỉ hỗ trợ API v{API_VERSION}")
            return
        try:
            if self.path == "/v1/infer":
                with self.server.lock:
                    busy = self.server.busy_left > 0
                    self.server.busy_left -= 1 if busy else 0
                if busy:
                    self._error(503, "BUSY", "GPU đang bận")
                    return
                req = InferRequest.model_validate(body)
                self._send(200, asyncio.run(self.server.fake.infer(req)).model_dump(mode="json"))
            elif self.path == "/v1/chat":
                req = ChatRequest.model_validate(body)
                out = asyncio.run(self.server.fake.chat(req)).model_dump(mode="json")
                if self.server.rogue_tool:
                    out["message"] = {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [{"name": self.server.rogue_tool, "arguments": {}}],
                    }
                self._send(200, out)
            elif self.path == "/v1/embed":
                req = EmbedRequest.model_validate(body)
                self._send(200, asyncio.run(self.server.fake.embed(req.texts)).model_dump())
            else:
                self._send(404, {"detail": "not found"})
        except ValidationError as exc:
            self._send(400, {"detail": f"{exc.error_count()} lỗi lược đồ"})


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--token", default="dev-token")
    ap.add_argument("--latency", type=float, default=0.5)
    args = ap.parse_args()
    server = FakeHostServer(args.port, args.token, latency=args.latency)
    print(f"Máy chủ giả: {server.url}  (token: {args.token})  — Ctrl+C để dừng")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


if __name__ == "__main__":
    main()
