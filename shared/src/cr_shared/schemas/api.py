"""API nội bộ giữa ứng dụng (client) và máy chủ suy luận (host) — phiên bản 1.

Client không gửi prompt tự do mà gửi dữ liệu có cấu trúc theo ``task``; gateway dựng prompt
từ template gắn với mô hình. Mỗi yêu cầu chỉ chứa một điều khoản và ngữ cảnh RAG của nó.

``/v1/chat`` là một bước của agent hỏi đáp: client gửi hội thoại (đã cắt gọn) và danh sách công
cụ; host trả câu trả lời hoặc yêu cầu gọi công cụ. Công cụ luôn chạy ở client, host không chạy.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .document import ClauseItem
from .review import AuditClauseOutput, ClassifyOutput, ContractMeta, MissingClauseOutput

API_VERSION = "1"
MAX_CONTEXT_ITEMS = 6
MAX_EMBED_TEXTS = 64

Task = Literal["CLASSIFY", "AUDIT_CLAUSE", "MISSING_CLAUSE", "CONSISTENCY"]
ToolName = Literal[
    "search_clauses",
    "get_clause",
    "list_findings",
    "lookup_playbook",
    "lookup_law",
    "reaudit_clause",
    "ask_user",
]
MAX_CHAT_MESSAGES = 24
MAX_MESSAGE_CHARS = 6000
MAX_CONTRACT_CHARS = 60000  # toàn văn hợp đồng trong ChatKnowledge
MAX_KNOWLEDGE_ITEMS = 80


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContextItem(_Strict):
    kind: Literal["PLAYBOOK_RULE", "LAW_ARTICLE"]
    ref_id: str  # "rule:12", "law:LTM2005-301"
    text: str = Field(min_length=1)


class InferRequest(_Strict):
    api_version: str = API_VERSION
    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    task: Task
    meta: ContractMeta | None = None
    clause: ClauseItem | None = None
    context: list[ContextItem] = Field(default=[], max_length=MAX_CONTEXT_ITEMS)
    max_output_tokens: int = Field(default=1024, gt=0, le=8192)
    # Lần hỏi lại duy nhất khi trích dẫn không kiểm chứng được: client nói rõ chỗ sai.
    retry_feedback: str | None = Field(default=None, max_length=1000)
    # Rà soát lại theo yêu cầu của người dùng trong khung hỏi đáp (công cụ reaudit_clause).
    focus: str | None = Field(default=None, max_length=300)

    @field_validator("request_id")
    @classmethod
    def _uuid(cls, v: str) -> str:
        uuid.UUID(v)  # ném ValueError nếu không phải UUID
        return v


class Usage(_Strict):
    prompt_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    latency_ms: int = Field(ge=0)


class InferResponse(_Strict):
    request_id: str
    task: Task
    model: str
    adapter_version: str | None = None
    prompt_version: str
    result: dict  # đã validate theo schema của task trên host
    usage: Usage

    def audit_output(self) -> AuditClauseOutput:
        """Đọc ``result`` của task AUDIT_CLAUSE thành model có kiểu."""
        if self.task != "AUDIT_CLAUSE":
            raise ValueError(f"task {self.task} không phải AUDIT_CLAUSE")
        return AuditClauseOutput.model_validate(self.result)

    def classify_output(self) -> ClassifyOutput:
        if self.task != "CLASSIFY":
            raise ValueError(f"task {self.task} không phải CLASSIFY")
        return ClassifyOutput.model_validate(self.result)

    def missing_output(self) -> MissingClauseOutput:
        if self.task != "MISSING_CLAUSE":
            raise ValueError(f"task {self.task} không phải MISSING_CLAUSE")
        return MissingClauseOutput.model_validate(self.result)


# ---------------------------------------------------------------- agent hỏi đáp: /v1/chat
class ToolSpec(_Strict):
    name: ToolName
    description: str = Field(max_length=500)
    parameters: dict  # JSON Schema tham số, sinh từ model Pydantic của công cụ


class ToolCall(_Strict):
    name: ToolName  # tên ngoài danh sách cố định -> phản hồi bị từ chối khi validate
    arguments: dict = {}


class ChatMessage(_Strict):
    role: Literal["user", "assistant", "tool"]
    content: str = Field(default="", max_length=MAX_MESSAGE_CHARS)
    tool_calls: list[ToolCall] = Field(default=[], max_length=4)  # do mô hình đề xuất
    tool_name: ToolName | None = None  # với role = "tool"


class ChatKnowledge(_Strict):
    """Nội dung đọc sẵn cho hỏi đáp: luật và Playbook trước, rồi toàn văn hợp đồng.

    Giống hệt nhau giữa các câu hỏi của một hợp đồng, nên máy chủ dùng lại được phần đã đọc
    (KV cache) và chỉ phải đọc thêm câu hỏi mới. Không đưa thứ hay đổi (rủi ro đang duyệt, giờ) vào.
    """

    laws: list[ContextItem] = Field(default=[], max_length=MAX_KNOWLEDGE_ITEMS)
    playbook: list[ContextItem] = Field(default=[], max_length=MAX_KNOWLEDGE_ITEMS)
    contract: str = Field(min_length=1, max_length=MAX_CONTRACT_CHARS)


class ChatRequest(_Strict):
    api_version: str = API_VERSION
    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    meta: ContractMeta | None = None
    # None: mô hình tự tra bằng công cụ. Chỉ gửi khi /v1/health có header X-Chat-Context.
    knowledge: ChatKnowledge | None = None
    messages: list[ChatMessage] = Field(min_length=1, max_length=MAX_CHAT_MESSAGES)
    tools: list[ToolSpec] = Field(default=[], max_length=10)
    max_output_tokens: int = Field(default=1024, gt=0, le=4096)

    @field_validator("request_id")
    @classmethod
    def _uuid(cls, v: str) -> str:
        uuid.UUID(v)
        return v


class ChatResponse(_Strict):
    request_id: str
    model: str
    adapter_version: str | None = None
    prompt_version: str
    message: ChatMessage  # câu trả lời (content) hoặc yêu cầu gọi công cụ (tool_calls)
    usage: Usage


class EmbedRequest(_Strict):
    api_version: str = API_VERSION
    texts: list[str] = Field(min_length=1, max_length=MAX_EMBED_TEXTS)


class EmbedResponse(_Strict):
    model: str
    vectors: list[list[float]]


class HealthResponse(_Strict):
    api_version: str
    model: str | None = None
    adapter_version: str | None = None
    # đổi prompt thì câu trả lời đã lưu ở client không còn dùng được (None: máy chủ bản cũ)
    prompt_version: str | None = None
    embed_model: str | None = None  # đổi model embedding thì client phải index lại tri thức
    gpu_ok: bool
    queue_size: int = Field(ge=0)


class ErrorResponse(_Strict):
    """Thân phản hồi lỗi: 401, 409, 413, 422, 503."""

    code: Literal["UNAUTHORIZED", "API_VERSION_MISMATCH", "TOO_LARGE", "BAD_MODEL_OUTPUT", "BUSY"]
    message: str
