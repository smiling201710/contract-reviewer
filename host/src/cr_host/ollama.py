"""Client tối giản cho API của Ollama (/api/chat, /api/embed, /api/ps, /api/version)."""

from __future__ import annotations

import httpx


class OllamaError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class OllamaBusy(OllamaError):
    """Ollama báo hàng đợi đầy (503)."""


class Ollama:
    def __init__(
        self,
        url: str,
        *,
        timeout: float = 170.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._client = httpx.AsyncClient(
            base_url=url.rstrip("/"),
            timeout=httpx.Timeout(timeout, connect=5.0),
            transport=transport,
            trust_env=False,  # Ollama nằm trong mạng nội bộ của compose, không đi qua proxy
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(self, path: str, body: dict) -> dict:
        try:
            resp = await self._client.post(path, json=body)
        except httpx.HTTPError as exc:
            raise OllamaError(f"Không gọi được Ollama: {exc.__class__.__name__}") from exc
        if resp.status_code == 503:
            raise OllamaBusy("Ollama đang quá tải", 503)
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("error", "")
            except ValueError:
                detail = ""
            raise OllamaError(f"Ollama trả mã {resp.status_code}: {detail[:200]}", resp.status_code)
        return resp.json()

    async def _get(self, path: str) -> dict:
        try:
            resp = await self._client.get(path)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise OllamaError(f"Không gọi được Ollama: {exc.__class__.__name__}") from exc
        return resp.json()

    async def chat(
        self,
        model: str,
        messages: list[dict],
        *,
        fmt: dict | None = None,
        tools: list[dict] | None = None,
        options: dict | None = None,
        keep_alive: str | None = None,
    ) -> dict:
        body: dict = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": False,  # câu trả lời phải là JSON/ngắn gọn; tắt chế độ "suy nghĩ" dài
            "options": options or {},
        }
        if fmt is not None:
            body["format"] = fmt
        if tools:
            body["tools"] = tools
        if keep_alive:
            body["keep_alive"] = keep_alive
        return await self._post("/api/chat", body)

    async def embed(self, model: str, texts: list[str], keep_alive: str | None = None) -> list:
        body: dict = {"model": model, "input": texts}
        if keep_alive:
            body["keep_alive"] = keep_alive
        return (await self._post("/api/embed", body))["embeddings"]

    async def ps(self) -> dict:
        return await self._get("/api/ps")

    async def version(self) -> str:
        return (await self._get("/api/version")).get("version", "?")
