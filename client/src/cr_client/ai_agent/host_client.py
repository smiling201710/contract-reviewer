"""Client gọi máy chủ suy luận nội bộ (API v1: /v1/health, /v1/infer, /v1/embed, /v1/chat).

- Chỉ cho HTTP thường với localhost (phát triển/kiểm thử); địa chỉ khác bắt buộc HTTPS.
- TLS tự ký: truyền đường dẫn chứng chỉ CA của máy chủ (``ca_cert``) để xác thực, không tắt verify.
- Lỗi được quy về các lớp ``HostError`` để pipeline quyết định thử lại hay dừng.
"""

from __future__ import annotations

import asyncio
import ssl
from typing import Protocol
from urllib.parse import urlparse

import httpx
from cr_shared.schemas import (
    API_VERSION,
    MAX_EMBED_TEXTS,
    ChatRequest,
    ChatResponse,
    EmbedRequest,
    EmbedResponse,
    ErrorResponse,
    HealthResponse,
    InferRequest,
    InferResponse,
)
from pydantic import ValidationError

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class HostError(Exception):
    retryable = False


class HostUnavailable(HostError):
    """Không kết nối được (máy chủ tắt, sai địa chỉ, quá thời gian chờ)."""

    retryable = True


class HostBusy(HostError):
    retryable = True


class HostUnauthorized(HostError):
    pass


class HostVersionMismatch(HostError):
    pass


class HostBadOutput(HostError):
    """Mô hình trả kết quả sai schema (máy chủ báo 422 hoặc client không đọc được)."""


class HostRequestError(HostError):
    pass


class HostClient(Protocol):
    """Giao diện chung của máy chủ thật (HttpHostClient) và máy chủ giả (FakeHostClient)."""

    name: str  # "FAKE" | "HOST"
    url: str | None

    async def health(self) -> HealthResponse: ...
    async def infer(self, request: InferRequest) -> InferResponse: ...
    async def embed(self, texts: list[str]) -> EmbedResponse: ...
    async def chat(self, request: ChatRequest) -> ChatResponse: ...
    async def aclose(self) -> None: ...


def check_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Địa chỉ máy chủ không hợp lệ: {url!r}")
    if parsed.scheme == "http" and parsed.hostname not in LOCAL_HOSTS:
        raise ValueError("Máy chủ ngoài localhost phải dùng HTTPS (hợp đồng là tài liệu nội bộ).")
    return url.rstrip("/")


_ERRORS = {
    "UNAUTHORIZED": HostUnauthorized,
    "API_VERSION_MISMATCH": HostVersionMismatch,
    "BAD_MODEL_OUTPUT": HostBadOutput,
    "BUSY": HostBusy,
    "TOO_LARGE": HostRequestError,
}
_STATUS = {
    401: HostUnauthorized,
    403: HostUnauthorized,
    409: HostVersionMismatch,
    413: HostRequestError,
    422: HostBadOutput,
    429: HostBusy,
    503: HostBusy,
}


class HttpHostClient:
    name = "HOST"

    def __init__(
        self,
        url: str,
        token: str,
        *,
        client_id: str = "desktop",
        ca_cert: str | None = None,
        timeout: float = 180.0,
        retries: int = 3,
        backoff: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.url = check_url(url)
        verify: ssl.SSLContext | bool = True
        if ca_cert:
            verify = ssl.create_default_context(cafile=ca_cert)
        self._client = httpx.AsyncClient(
            base_url=self.url,
            headers={
                "Authorization": f"Bearer {token}",
                "X-Client-Id": client_id,
                "X-Api-Version": API_VERSION,
            },
            timeout=httpx.Timeout(timeout, connect=5.0),
            verify=verify,
            transport=transport,
            trust_env=False,  # không đi qua proxy hệ thống: dữ liệu chỉ đi thẳng tới máy chủ nội bộ
        )
        self.retries = retries
        self.backoff = backoff

    async def aclose(self) -> None:
        await self._client.aclose()

    def _why_unreachable(self, exc: httpx.TransportError) -> str:
        """Lý do bằng tiếng Việt kèm việc cần làm; lỗi gốc giữ ở ``__cause__`` cho nhật ký."""
        if "CERTIFICATE" in str(exc).upper():
            return (
                f"Chứng chỉ của máy chủ {self.url} không được tin cậy. "
                "Chọn đúng tệp chứng chỉ CA trong Cài đặt."
            )
        return (
            f"Không kết nối được máy chủ {self.url}. Kiểm tra Docker và dịch vụ máy chủ AI đang "
            "chạy, địa chỉ trong Cài đặt đúng."
        )

    async def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        attempt = 0
        while True:
            attempt += 1
            try:
                resp = await self._client.request(method, path, json=body)
            except httpx.TimeoutException:
                err: HostError = HostUnavailable(
                    "Máy chủ không trả lời kịp. Máy chủ có thể đang bận hoặc đang nạp mô hình; "
                    "thử lại sau ít phút."
                )
            except httpx.TransportError as exc:
                err = HostUnavailable(self._why_unreachable(exc))
            else:
                if resp.status_code < 400:
                    try:
                        return resp.json()
                    except ValueError as exc:
                        raise HostBadOutput("Máy chủ trả về dữ liệu không phải JSON.") from exc
                err = self._error(resp)
            if not err.retryable or attempt >= self.retries:
                raise err
            await asyncio.sleep(self.backoff * 2 ** (attempt - 1))

    @staticmethod
    def _error(resp: httpx.Response) -> HostError:
        try:
            body = ErrorResponse.model_validate(resp.json())
            return _ERRORS[body.code](body.message)
        except (ValueError, ValidationError, KeyError):
            cls = _STATUS.get(resp.status_code, HostRequestError)
            return cls(f"Máy chủ trả mã {resp.status_code}.")

    async def health(self) -> HealthResponse:
        data = await self._call("GET", "/v1/health")
        try:
            health = HealthResponse.model_validate(data)
        except ValidationError as exc:
            raise HostBadOutput(
                f"Phản hồi /v1/health sai lược đồ: {exc.error_count()} lỗi"
            ) from exc
        if health.api_version != API_VERSION:
            raise HostVersionMismatch(
                f"Máy chủ dùng API v{health.api_version}, ứng dụng cần v{API_VERSION}."
            )
        return health

    async def infer(self, request: InferRequest) -> InferResponse:
        data = await self._call("POST", "/v1/infer", request.model_dump(mode="json"))
        try:
            response = InferResponse.model_validate(data)
        except ValidationError as exc:
            raise HostBadOutput(f"Phản hồi /v1/infer sai lược đồ: {exc.error_count()} lỗi") from exc
        if response.request_id != request.request_id or response.task != request.task:
            raise HostBadOutput("Phản hồi không khớp yêu cầu (request_id/task).")
        return response

    async def chat(self, request: ChatRequest) -> ChatResponse:
        data = await self._call("POST", "/v1/chat", request.model_dump(mode="json"))
        try:
            # ToolName là Literal: tên công cụ ngoài danh sách cố định bị từ chối ở đây
            response = ChatResponse.model_validate(data)
        except ValidationError as exc:
            raise HostBadOutput(f"Phản hồi /v1/chat sai lược đồ: {exc.error_count()} lỗi") from exc
        if response.request_id != request.request_id:
            raise HostBadOutput("Phản hồi không khớp yêu cầu (request_id).")
        return response

    async def embed(self, texts: list[str]) -> EmbedResponse:
        vectors: list[list[float]] = []
        model = ""
        for i in range(0, len(texts), MAX_EMBED_TEXTS):
            chunk = texts[i : i + MAX_EMBED_TEXTS]
            data = await self._call("POST", "/v1/embed", EmbedRequest(texts=chunk).model_dump())
            try:
                resp = EmbedResponse.model_validate(data)
            except ValidationError as exc:
                raise HostBadOutput("Phản hồi /v1/embed sai lược đồ.") from exc
            if len(resp.vectors) != len(chunk):
                raise HostBadOutput("Số vector trả về khác số đoạn gửi đi.")
            vectors += resp.vectors
            model = resp.model
        return EmbedResponse(model=model, vectors=vectors)
