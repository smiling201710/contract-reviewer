"""Máy chủ suy luận giả (FakeHostClient).

Cùng giao diện với HttpHostClient, chạy ngay trong ứng dụng.

Dùng cho walking skeleton, demo khi chưa có máy chủ GPU (Module 8) và kiểm thử. Không có mô hình:
- CLASSIFY: nhận loại hợp đồng theo từ khóa ở tiêu đề.
- AUDIT_CLAUSE: dò vài mẫu câu rủi ro, trả ``LLMFinding`` như một mô hình nhỏ đã fine-tune;
  có thể bật ``quote_noise`` để trích dẫn bị lệch nhẹ (kiểm tra bộ kiểm chứng).
- MISSING_CLAUSE: xác nhận lại danh sách thiếu mà client đề xuất.
- /v1/embed: vector "băm âm tiết" (bag of syllables + bigram), đủ để thử RAG theo từ vựng,
  KHÔNG có nghĩa ngữ nghĩa như model embedding thật.
- /v1/chat: một "mô hình" ReAct viết tay. Đọc câu hỏi, chọn công cụ theo từ khóa, đọc kết quả
  công cụ rồi trả lời kèm trích dẫn nguyên văn. Các chế độ ``chat_mode`` mô phỏng lỗi của mô hình
  thật: "loop" (gọi công cụ mãi), "bad_quote" (bịa trích dẫn ở lần trả lời đầu), "bad_args"
  (tham số công cụ sai kiểu).
"""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import math
import re
import time
import unicodedata

from cr_shared.schemas import (
    API_VERSION,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    EmbedResponse,
    HealthResponse,
    InferRequest,
    InferResponse,
    Usage,
)

from .host_client import HostRequestError, HostUnavailable
from .request_builder import guess_meta
from .verifier import strip_label

FAKE_MODEL = "fake-rules-v1"
FAKE_EMBED_MODEL = "fake-hash-256"
FAKE_PROMPT_VERSION = "fake-1"
EMBED_DIM = 256
HALLUCINATED_QUOTE = "Bên A từ bỏ mọi quyền khiếu nại đối với Bên B"

_PATTERNS = [
    (
        "PENALTY",
        r"phạt\s+(\d+(?:[.,]\d+)?)\s*%[^.;\n]{0,40}",
        lambda v: "HIGH" if v > 8 else None,
        "Mức phạt vượt 8% giá trị phần nghĩa vụ bị vi phạm (hợp đồng thương mại).",
        "Điều 301 Luật Thương mại 2005",
        "Mức phạt không vượt quá 8% giá trị phần nghĩa vụ bị vi phạm.",
    ),
    (
        "PAYMENT",
        r"trong vòng\s+(\d+)\s+ngày",
        lambda v: "MEDIUM" if v > 30 else None,
        "Thời hạn thanh toán dài hơn chuẩn 30 ngày của Playbook.",
        None,
        "trong vòng 30 ngày",
    ),
    (
        "AUTO_RENEWAL",
        r"tự động gia hạn(?: thêm \d+ (?:ngày|tháng|năm))?",
        lambda v: "HIGH",
        "Tự động gia hạn khi không bên nào phản đối; nên yêu cầu đồng ý bằng văn bản.",
        None,
        "Hợp đồng chỉ được gia hạn khi hai bên đồng ý bằng văn bản.",
    ),
    (
        "TERMINATION",
        r"đơn phương chấm dứt hợp đồng[^.;\n]{0,40}",
        lambda v: "MEDIUM",
        "Quyền đơn phương chấm dứt không có căn cứ và thời hạn báo trước rõ ràng.",
        "Điều 428 Bộ luật Dân sự 2015",
        None,
    ),
    (
        "LIABILITY",
        r"không chịu trách nhiệm[^.;\n]{0,40}",
        lambda v: "MEDIUM",
        "Điều khoản loại trừ trách nhiệm của một bên.",
        "Điều 302 Luật Thương mại 2005",
        None,
    ),
    (
        "CONFIDENTIALITY",
        r"bí mật[^.;\n]{0,30}?trong thời hạn\s+(\d+)\s+năm",
        lambda v: "LOW" if v < 2 else None,
        "Thời hạn bảo mật ngắn hơn chuẩn 02 năm của Playbook.",
        None,
        "trong thời hạn 02 năm sau khi chấm dứt",
    ),
]


def _syllables(text: str) -> list[str]:
    text = unicodedata.normalize("NFC", text).lower()
    words = re.findall(r"[^\W_]+", text)
    return words + [f"{a} {b}" for a, b in itertools.pairwise(words)]


def hash_embed(text: str, dim: int = EMBED_DIM) -> list[float]:
    vec = [0.0] * dim
    for tok in _syllables(text):
        h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "little")
        vec[h % dim] += 1.0 if (h >> 32) & 1 else -1.0
    norm = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / norm for x in vec]


def _noisy(quote: str) -> str:
    """Lỗi trích dẫn điển hình của mô hình nhỏ: viết hoa chữ đầu, mất dấu ở một từ."""
    words = quote.split(" ")
    if len(words) > 3:
        plain = unicodedata.normalize("NFD", words[1])
        words[1] = "".join(ch for ch in plain if not unicodedata.combining(ch))
    out = " ".join(words)
    return out[:1].upper() + out[1:]


def _trim_word(text: str, start: int, end: int) -> int:
    if end < len(text) and text[end].isalnum() and " " in text[start:end]:
        end = text.rfind(" ", start, end)
    while end > start and text[end - 1] in " ,":
        end -= 1
    return end


class FakeHostClient:
    name = "FAKE"
    url = None

    def __init__(
        self,
        latency: float = 0.0,
        *,
        quote_noise: bool = False,
        hallucinate: bool | str = False,
        fail_health: bool = False,
        chat_mode: str = "normal",
    ):
        self.latency = latency  # giây cho mỗi AUDIT_CLAUSE (mô phỏng thời gian sinh của GPU)
        self.quote_noise = quote_noise  # trích dẫn lệch nhẹ; hết lệch khi được hỏi lại
        self.hallucinate = hallucinate  # True: bịa 1 trích dẫn, hỏi lại thì bỏ; "always": không bỏ
        self.fail_health = fail_health
        self.chat_mode = chat_mode
        self.calls: list[InferRequest] = []
        self.chat_calls: list[ChatRequest] = []

    async def aclose(self) -> None:
        return None

    async def health(self) -> HealthResponse:
        if self.fail_health:
            raise HostUnavailable("Máy chủ giả đang tắt.")
        return HealthResponse(
            api_version=API_VERSION,
            model=FAKE_MODEL,
            prompt_version=FAKE_PROMPT_VERSION,
            embed_model=FAKE_EMBED_MODEL,
            gpu_ok=True,
            queue_size=0,
        )

    async def embed(self, texts: list[str]) -> EmbedResponse:
        return EmbedResponse(model=FAKE_EMBED_MODEL, vectors=[hash_embed(t) for t in texts])

    async def chat(self, request: ChatRequest) -> ChatResponse:
        self.chat_calls.append(request)
        if self.latency:
            await asyncio.sleep(self.latency / 4)
        return await fake_chat(self, request)

    async def infer(self, request: InferRequest) -> InferResponse:
        self.calls.append(request)
        t0 = time.monotonic()
        if request.task == "AUDIT_CLAUSE" and self.latency:
            await asyncio.sleep(self.latency)
        handler = {
            "CLASSIFY": self._classify,
            "AUDIT_CLAUSE": self._audit,
            "MISSING_CLAUSE": self._missing,
        }.get(request.task)
        if handler is None:
            raise HostRequestError(f"Máy chủ giả chưa hỗ trợ task {request.task}")
        result = handler(request)
        return InferResponse(
            request_id=request.request_id,
            task=request.task,
            model=FAKE_MODEL,
            prompt_version=FAKE_PROMPT_VERSION,
            result=result,
            usage=Usage(
                prompt_tokens=len(request.clause.text if request.clause else "") // 4,
                output_tokens=50,
                latency_ms=int((time.monotonic() - t0) * 1000),
            ),
        )

    # ------------------------------------------------------------------ task
    @staticmethod
    def _classify(request: InferRequest) -> dict:
        meta = guess_meta(request.clause.text if request.clause else "")
        return {
            "contract_type": meta.contract_type,
            "is_commercial": meta.is_commercial,
            "parties": [],
        }

    def _audit(self, request: InferRequest) -> dict:
        assert request.clause is not None
        findings = []
        for line in request.clause.text.split("\n"):
            for category, pattern, level_of, explanation, legal, suggestion in _PATTERNS:
                for m in re.finditer(pattern, line, re.IGNORECASE):
                    value = float(m.group(1).replace(",", ".")) if m.groups() else 0.0
                    level = level_of(value)
                    if level is None:
                        continue
                    quote = line[m.start() : _trim_word(line, m.start(), m.end())]
                    if self.quote_noise and not request.retry_feedback:
                        quote = _noisy(quote)
                    findings.append(
                        {
                            "category": category,
                            "risk_level": level,
                            "exact_quote": quote,
                            "explanation": explanation,
                            "legal_basis": legal,
                            "suggested_text": suggestion,
                        }
                    )
        if self.hallucinate == "always" or (self.hallucinate and not request.retry_feedback):
            findings.append(
                {
                    "category": "WAIVER",
                    "risk_level": "HIGH",
                    "exact_quote": HALLUCINATED_QUOTE,
                    "explanation": "Bên A từ bỏ quyền khiếu nại.",
                    "legal_basis": None,
                    "suggested_text": None,
                }
            )
        return {"findings": findings}

    @staticmethod
    def _missing(request: InferRequest) -> dict:
        # Client gửi ứng viên thiếu dưới dạng ngữ cảnh PLAYBOOK_RULE; máy chủ giả xác nhận cả.
        missing = []
        for c in request.context:
            category = c.text.split("]", 1)[0].lstrip("[") if c.text.startswith("[") else "OTHER"
            missing.append(
                {
                    "category": category,
                    "reason": "Hợp đồng chưa có nội dung này.",
                    "risk_level": "MEDIUM",
                    "template_text": None,
                }
            )
        return {"missing": missing}


# ====================================================================== /v1/chat
_VAGUE = ("cái này", "thế nào", "ok không")


def _fold_text(text: str) -> str:
    plain = unicodedata.normalize("NFD", text.lower()).replace("đ", "d")
    return "".join(ch for ch in plain if not unicodedata.combining(ch))


def _best_line(text: str, question: str) -> str:
    """Dòng (bỏ nhãn đánh số) có nhiều âm tiết chung với câu hỏi nhất; cắt ở ranh giới từ."""
    q = set(_fold_text(question).split())
    lines = [strip_label(x) for x in text.split("\n")]
    lines = [x for x in lines if len(x) > 15] or [text.strip()]
    best = max(lines, key=lambda x: len(q & set(_fold_text(x).split())))
    if len(best) > 160:
        cut = best.rfind(" ", 0, 160)
        best = best[: cut if cut > 40 else 160]
    return best.rstrip(" ,;:.")


def _tool(name: str, **arguments) -> dict:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"name": name, "arguments": arguments}],
    }


def _answer(text: str) -> dict:
    return {"role": "assistant", "content": text}


class _FakeChatModel:
    """Một bước ReAct dựa trên từ khóa. Chỉ dùng thông tin có trong hội thoại."""

    def __init__(self, mode: str):
        self.mode = mode

    def step(self, request: ChatRequest) -> dict:
        msgs = request.messages
        last_user = max(i for i, m in enumerate(msgs) if m.role == "user")
        question = msgs[last_user].content
        turn = msgs[last_user + 1 :]
        tools_done = [m for m in turn if m.role == "tool"]
        feedback = msgs[last_user].content.startswith("[Kiểm chứng]")
        if feedback:  # client báo trích dẫn sai: tìm câu hỏi gốc
            question = next(
                (
                    m.content
                    for m in reversed(msgs[:last_user])
                    if m.role == "user" and not m.content.startswith("[Kiểm chứng]")
                ),
                question,
            )
            tools_done = [m for m in msgs if m.role == "tool"][-3:]
        q = _fold_text(question)

        if self.mode == "loop":
            return _tool("search_clauses", query=question)
        if self.mode == "bad_args" and not tools_done:
            return _tool("get_clause", clause_id=12345)

        if not tools_done:
            if len(question.split()) < 3 or any(v in question.lower() for v in _VAGUE):
                return _tool("ask_user", question="Bạn muốn hỏi về điều khoản hay nội dung nào?")
            if "rui ro" in q:
                return _tool("list_findings")
            if "luat" in q or "can cu" in q or "quy dinh" in q:
                return _tool("lookup_law", query=question)
            if "playbook" in q or "chuan" in q:
                return _tool("lookup_playbook", query=question)
            return _tool("search_clauses", query=question)

        last = tools_done[-1]
        data = json.loads(last.content or "{}")
        if "error" in data:
            if last.tool_name == "get_clause" and len(tools_done) < 3:
                return _tool("search_clauses", query=question)
            return _answer("Chưa đủ căn cứ để trả lời câu hỏi này.")
        if last.tool_name == "ask_user":
            answer = data.get("answer", "")
            return _tool("search_clauses", query=answer or question)
        if last.tool_name == "search_clauses":
            results = data.get("results", [])
            if not results:
                return _answer("Không tìm thấy điều khoản nào liên quan trong hợp đồng.")
            top = results[0]
            if "ra soat lai" in q:
                return _tool("reaudit_clause", clause_id=top["clause_id"], focus=question[:200])
            return _tool("get_clause", clause_id=top["clause_id"])
        if last.tool_name == "get_clause":
            quote = _best_line(data["text"], question)
            if self.mode == "bad_quote" and not feedback:
                quote = "Bên B được miễn mọi trách nhiệm trong mọi trường hợp"
            return _answer(f"Theo {data['title']}: “{quote}” [{data['clause_id']}].")
        if last.tool_name == "list_findings":
            found = data.get("findings", [])
            if not found:
                return _answer("Phiên này chưa có rủi ro nào.")
            top = found[0]
            return _answer(
                f"Có {len(found)} rủi ro. Cao nhất: {top['category']} – “{top['quote']}” "
                f"[{top['clause_id']}]. {top['explanation']}"
            )
        if last.tool_name in ("lookup_law", "lookup_playbook"):
            results = data.get("results", [])
            if not results:
                return _answer("Không tìm thấy căn cứ phù hợp trong dữ liệu tra cứu.")
            return _answer(
                f"Căn cứ liên quan: {results[0]['text'][:300]} [{results[0]['ref_id']}]."
            )
        if last.tool_name == "reaudit_clause":
            new = data.get("new_findings", [])
            if not new:
                return _answer("Rà soát lại không phát hiện thêm rủi ro.")
            items = "; ".join(f"{f['category']} – “{f['quote']}”" for f in new[:3])
            return _answer(f"Rà soát lại {data['clause_id']}: {len(new)} đề xuất mới: {items}.")
        return _answer("Chưa đủ căn cứ để trả lời câu hỏi này.")


async def fake_chat(host: FakeHostClient, request: ChatRequest) -> ChatResponse:
    message = _FakeChatModel(host.chat_mode).step(request)
    return ChatResponse(
        request_id=request.request_id,
        model=FAKE_MODEL,
        prompt_version=FAKE_PROMPT_VERSION,
        message=ChatMessage.model_validate(message),
        usage=Usage(
            prompt_tokens=sum(len(m.content) for m in request.messages) // 4,
            output_tokens=30,
            latency_ms=1,
        ),
    )
