"""Ứng dụng FastAPI của gateway: /v1/health, /v1/infer, /v1/embed, /v1/chat.

Mã lỗi (ErrorResponse): 401 UNAUTHORIZED · 409 API_VERSION_MISMATCH · 413 TOO_LARGE ·
422 BAD_MODEL_OUTPUT (mô hình trả sai schema sau khi đã thử lại) · 503 BUSY (hàng đợi đầy hoặc
Ollama chưa sẵn sàng; client lùi thời gian rồi thử lại). Yêu cầu sai lược đồ: 400.

Log chỉ có siêu dữ liệu (request_id, task, client, số token, độ trễ, mã trả về); không bao giờ
ghi nội dung điều khoản, prompt hay câu trả lời.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from cr_shared.schemas import (
    API_VERSION,
    MAX_MESSAGE_CHARS,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    EmbedRequest,
    EmbedResponse,
    ErrorResponse,
    HealthResponse,
    InferRequest,
    InferResponse,
    ToolCall,
    Usage,
)
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ValidationError

from .auth import TokenEntry, TokenStore
from .config import Settings
from .ollama import Ollama, OllamaBusy, OllamaError
from .prompts import (
    OUTPUT_MODELS,
    PROMPT_VERSION,
    chat_messages,
    infer_messages,
    ollama_tools,
    output_schema,
)

log = logging.getLogger("cr_host")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Limiter:
    """Tối đa ``parallel`` yêu cầu chạy cùng lúc, ``max_queue`` yêu cầu chờ; quá thì 503."""

    def __init__(self, parallel: int, max_queue: int):
        self._sem = asyncio.Semaphore(parallel)
        self.max_queue = max_queue
        self.waiting = 0
        self.active = 0

    @property
    def size(self) -> int:
        return self.waiting + self.active

    @asynccontextmanager
    async def slot(self):
        if self.waiting >= self.max_queue and self._sem.locked():
            raise ApiError(503, "BUSY", "Máy chủ đang bận, thử lại sau.")
        self.waiting += 1
        try:
            await self._sem.acquire()
        finally:
            self.waiting -= 1
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1
            self._sem.release()


def _short_errors(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])[:600]


def create_app(settings: Settings | None = None, ollama: Ollama | None = None) -> FastAPI:
    s = settings or Settings.from_env()
    tokens = TokenStore(s.tokens_file)
    state: dict = {"ollama": ollama, "limiter": None}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if state["ollama"] is None:
            state["ollama"] = Ollama(s.ollama_url, timeout=s.request_timeout)
        state["limiter"] = Limiter(s.parallel, s.max_queue)
        yield
        await state["ollama"].aclose()

    app = FastAPI(
        title="Contract Reviewer inference gateway",
        version=API_VERSION,
        lifespan=lifespan,
        docs_url=None,  # không phơi trang tài liệu ra mạng
        redoc_url=None,
        openapi_url=None,
    )

    def limiter() -> Limiter:
        if state["limiter"] is None:  # dùng không qua lifespan (kiểm thử)
            state["limiter"] = Limiter(s.parallel, s.max_queue)
        return state["limiter"]

    def ol() -> Ollama:
        if state["ollama"] is None:
            state["ollama"] = Ollama(s.ollama_url, timeout=s.request_timeout)
        return state["ollama"]

    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError):
        body = ErrorResponse(code=exc.code, message=exc.message).model_dump()
        return JSONResponse(body, status_code=exc.status)

    # ------------------------------------------------------------------ kiểm tra chung
    def check_token(request: Request) -> TokenEntry:
        auth = request.headers.get("authorization", "")
        token = auth[7:] if auth.lower().startswith("bearer ") else None
        entry = tokens.lookup(token)
        if entry is None:
            raise ApiError(401, "UNAUTHORIZED", "Token không hợp lệ hoặc đã bị thu hồi.")
        if entry.expired():
            audit("token_expired", client=entry.client)
            raise ApiError(
                401,
                "UNAUTHORIZED",
                f"Token đã hết hạn ngày {entry.expires_on:%d/%m/%Y}. "
                "Xin quản trị máy chủ cấp token mới.",
            )
        claimed = request.headers.get("x-client-id")
        if claimed and claimed != entry.client:
            raise ApiError(401, "UNAUTHORIZED", "X-Client-Id không khớp token.")
        version = request.headers.get("x-api-version")
        if version and version != API_VERSION:
            raise ApiError(409, "API_VERSION_MISMATCH", f"Máy chủ dùng API v{API_VERSION}.")
        return entry

    def authenticate(request: Request) -> str:
        return check_token(request).client

    async def read_model(request: Request, model: type[BaseModel]):
        length = request.headers.get("content-length")
        if length and int(length) > s.max_body_bytes:
            raise ApiError(413, "TOO_LARGE", "Yêu cầu quá lớn.")
        raw = await request.body()
        if len(raw) > s.max_body_bytes:
            raise ApiError(413, "TOO_LARGE", "Yêu cầu quá lớn.")
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            raise ApiError(400, "TOO_LARGE", "Thân yêu cầu không phải JSON.") from None
        if isinstance(data, dict) and data.get("api_version", API_VERSION) != API_VERSION:
            raise ApiError(409, "API_VERSION_MISMATCH", f"Máy chủ dùng API v{API_VERSION}.")
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            # 400 chứ không phải 422: 422 dành cho "mô hình trả sai schema"
            detail = {"detail": f"Yêu cầu sai lược đồ: {exc.error_count()} lỗi"}
            raise _Raw(JSONResponse(detail, status_code=400)) from None

    async def guarded(request: Request, work: Callable[[], Awaitable]) -> object:
        """Chạy trong hàng đợi; client ngắt kết nối thì hủy công việc đang chạy."""
        async with limiter().slot():
            task = asyncio.ensure_future(work())
            while True:
                done, _ = await asyncio.wait({task}, timeout=0.5)
                if done:
                    break
                if await request.is_disconnected():
                    task.cancel()
                    raise _Raw(Response(status_code=499))
            try:
                return task.result()
            except OllamaBusy:
                raise ApiError(503, "BUSY", "GPU đang bận, thử lại sau.") from None
            except OllamaError as exc:
                log.warning("ollama_error status=%s", exc.status)
                raise ApiError(503, "BUSY", "Máy chủ mô hình chưa sẵn sàng.") from None

    def audit(event: str, **fields) -> None:
        log.info("%s %s", event, " ".join(f"{k}={v}" for k, v in fields.items()))

    @app.exception_handler(_Raw)
    async def _raw_response(_request: Request, raw: _Raw):
        return raw.response

    # ------------------------------------------------------------------ endpoint
    @app.get("/v1/health")
    async def health(request: Request):
        entry = check_token(request)
        gpu_ok = False
        try:
            ps = await ol().ps()
            models = ps.get("models", [])
            gpu_ok = not models or any(m.get("size_vram", 0) > 0 for m in models)
        except OllamaError:
            gpu_ok = False
        body = HealthResponse(
            api_version=API_VERSION,
            model=s.model,
            adapter_version=s.adapter_version,
            prompt_version=PROMPT_VERSION,
            embed_model=s.embed_model,
            gpu_ok=gpu_ok,
            queue_size=limiter().size,
        ).model_dump()
        # hạn token đi trong header, không trong thân: client bản cũ kiểm schema chặt vẫn đọc được
        expires = entry.expires_on.isoformat() if entry.expires_on else "never"
        return JSONResponse(
            body, headers={"X-Token-Expires": expires, "X-Chat-Context": str(s.num_ctx)}
        )

    @app.post("/v1/infer")
    async def infer(request: Request):
        client = authenticate(request)
        req = await read_model(request, InferRequest)
        if req.task not in OUTPUT_MODELS:
            return JSONResponse({"detail": f"Task {req.task} chưa hỗ trợ"}, status_code=400)
        t0 = time.monotonic()
        try:
            result, usage = await guarded(request, lambda: _infer(req))
        except ApiError as exc:
            audit(
                "infer", request_id=req.request_id, task=req.task, client=client, status=exc.status
            )
            raise
        usage.latency_ms = int((time.monotonic() - t0) * 1000)
        audit(
            "infer",
            request_id=req.request_id,
            task=req.task,
            client=client,
            status=200,
            prompt_tokens=usage.prompt_tokens,
            output_tokens=usage.output_tokens,
            latency_ms=usage.latency_ms,
        )
        return InferResponse(
            request_id=req.request_id,
            task=req.task,
            model=s.model,
            adapter_version=s.adapter_version,
            prompt_version=PROMPT_VERSION,
            result=result,
            usage=usage,
        ).model_dump(mode="json")

    async def _infer(req: InferRequest):
        out_model = OUTPUT_MODELS[req.task]
        messages = infer_messages(req)
        options = {
            "temperature": 0,
            "seed": 42,
            "num_ctx": s.num_ctx,
            "num_predict": req.max_output_tokens,
        }
        usage = Usage(prompt_tokens=0, output_tokens=0, latency_ms=0)
        last_error = ""
        for _attempt in range(1 + s.max_retries):
            data = await ol().chat(
                s.model,
                messages,
                fmt=output_schema(req.task),
                options=options,
                keep_alive=s.keep_alive,
            )
            usage.prompt_tokens += data.get("prompt_eval_count", 0) or 0
            usage.output_tokens += data.get("eval_count", 0) or 0
            content = (data.get("message") or {}).get("content", "")
            try:
                return out_model.model_validate_json(content).model_dump(mode="json"), usage
            except ValidationError as exc:
                last_error = _short_errors(exc)
            messages = [
                *messages,
                {"role": "assistant", "content": content[:4000]},
                {
                    "role": "user",
                    "content": f"JSON chưa đúng schema ({last_error}). Trả lại JSON đúng schema.",
                },
            ]
        raise ApiError(422, "BAD_MODEL_OUTPUT", f"Mô hình trả sai schema: {last_error}"[:500])

    @app.post("/v1/embed")
    async def embed(request: Request):
        client = authenticate(request)
        req = await read_model(request, EmbedRequest)
        t0 = time.monotonic()
        vectors = await guarded(request, lambda: ol().embed(s.embed_model, req.texts, s.keep_alive))
        if len(vectors) != len(req.texts):
            raise ApiError(422, "BAD_MODEL_OUTPUT", "Số vector khác số đoạn.")
        audit(
            "embed",
            client=client,
            n=len(req.texts),
            status=200,
            latency_ms=int((time.monotonic() - t0) * 1000),
        )
        return EmbedResponse(model=s.embed_model, vectors=vectors).model_dump()

    @app.post("/v1/chat")
    async def chat(request: Request):
        client = authenticate(request)
        req = await read_model(request, ChatRequest)
        t0 = time.monotonic()
        message, usage = await guarded(request, lambda: _chat(req))
        usage.latency_ms = int((time.monotonic() - t0) * 1000)
        audit(
            "chat",
            request_id=req.request_id,
            client=client,
            status=200,
            tool_calls=len(message.tool_calls),
            prompt_tokens=usage.prompt_tokens,
            output_tokens=usage.output_tokens,
            latency_ms=usage.latency_ms,
        )
        return ChatResponse(
            request_id=req.request_id,
            model=s.model,
            adapter_version=s.adapter_version,
            prompt_version=PROMPT_VERSION,
            message=message,
            usage=usage,
        ).model_dump(mode="json")

    async def _chat(req: ChatRequest):
        allowed = {t.name for t in req.tools}
        names = ", ".join(sorted(allowed))
        messages = chat_messages(req)
        tools = ollama_tools(req)
        options = {"temperature": 0.2, "num_ctx": s.num_ctx, "num_predict": req.max_output_tokens}
        if req.knowledge:  # cùng câu hỏi thì cùng câu trả lời
            options |= {"temperature": 0, "seed": 42}
        usage = Usage(prompt_tokens=0, output_tokens=0, latency_ms=0)
        problem = ""
        for _attempt in range(1 + min(s.max_retries, 1)):
            data = await ol().chat(
                s.model, messages, tools=tools, options=options, keep_alive=s.keep_alive
            )
            usage.prompt_tokens += data.get("prompt_eval_count", 0) or 0
            usage.output_tokens += data.get("eval_count", 0) or 0
            raw = data.get("message") or {}
            calls, problem = _parse_tool_calls(raw.get("tool_calls") or [], allowed)
            if not problem:
                content = (raw.get("content") or "").strip()[:MAX_MESSAGE_CHARS]
                if calls or content:
                    return ChatMessage(role="assistant", content=content, tool_calls=calls), usage
                problem = "câu trả lời rỗng"
            messages = [
                *messages,
                {"role": "assistant", "content": (raw.get("content") or "")[:2000]},
                {
                    "role": "user",
                    "content": f"Lỗi: {problem}. Chỉ dùng các công cụ: {names}.",
                },
            ]
        raise ApiError(422, "BAD_MODEL_OUTPUT", f"Mô hình trả lời không hợp lệ: {problem}"[:500])

    return app


def _parse_tool_calls(raw_calls: list, allowed: set[str]) -> tuple[list[ToolCall], str]:
    calls: list[ToolCall] = []
    for c in raw_calls[:4]:
        fn = c.get("function") or {}
        name = fn.get("name", "")
        if name not in allowed:
            return [], f"công cụ không tồn tại: {name[:40]!r}"
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                return [], f"tham số của {name} không phải JSON"
        if not isinstance(args, dict):
            return [], f"tham số của {name} phải là object"
        try:
            calls.append(ToolCall(name=name, arguments=args))
        except ValidationError:
            return [], f"công cụ không tồn tại: {name[:40]!r}"
    return calls, ""


class _Raw(Exception):
    def __init__(self, response: Response):
        super().__init__("raw response")
        self.response = response
