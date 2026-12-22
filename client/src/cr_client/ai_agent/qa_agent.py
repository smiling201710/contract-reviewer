"""Agent hỏi đáp về hợp đồng đang mở (LangGraph, mẫu ReAct), F24 + F29.

    câu hỏi ─► model (host /v1/chat) ──(tool_calls)──► tools (chạy ở client) ──► model …
                     │                                   └─ ask_user: interrupt, chờ người dùng
                     └──(trả lời)──► verify ──(trích dẫn sai, còn 1 lượt)──► model
                                        └──► câu trả lời + trích dẫn đã kiểm chứng

Giới hạn: tối đa ``max_steps`` (8) lần gọi công cụ và ``timeout`` (120 s) cho mỗi câu hỏi; vượt
thì trả lời "chưa đủ căn cứ" thay vì đoán. Hội thoại nhiều lượt nằm trong state của thread
``qa:<phiên>`` (checkpoint SQLite cục bộ); host chỉ nhận các lượt gần nhất và không lưu gì.
"""

from __future__ import annotations

import asyncio
import operator
import re
import time
from dataclasses import dataclass
from typing import Annotated, TypedDict

from cr_shared.schemas import (
    MAX_CHAT_MESSAGES,
    MAX_MESSAGE_CHARS,
    ChatMessage,
    ChatRequest,
    ClauseItem,
    Span,
)
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict

from .checkpoint import make_serializer
from .host_client import HostClient, HostError, HostUnauthorized, HostVersionMismatch
from .tools import AskUserArgs, ToolBox, ToolContext, dump_result, tool_specs
from .verifier import strip_label

MAX_STEPS = 8
TIMEOUT_S = 120.0
FEEDBACK_PREFIX = "[Kiểm chứng]"
GAVE_UP = "Chưa đủ căn cứ để trả lời"

_QUOTE = re.compile(r"[“\"]([^”\"]{8,400})[”\"]")
_CLAUSE_REF = re.compile(r"\[(c\d{2,3})\]")


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str
    clause_id: str | None = None
    span: Span | None = None  # None = không tìm thấy nguyên văn, giao diện không highlight
    score: float = 0.0


class QAAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    citations: list[Citation] = []
    steps: int = 0  # số lần gọi công cụ
    tools: list[str] = []
    gave_up: bool = False


class QAState(TypedDict, total=False):
    messages: Annotated[list[ChatMessage], operator.add]
    steps: int
    tools_used: list[str]  # công cụ đã gọi trong câu hỏi hiện tại
    started: float
    verify_retries: int
    answer: QAAnswer | None


@dataclass
class QAOutcome:
    """Kết quả một lượt: hoặc câu trả lời, hoặc câu agent hỏi lại người dùng."""

    answer: QAAnswer | None = None
    question: str | None = None


def trim_history(messages: list[ChatMessage], limit: int = MAX_CHAT_MESSAGES) -> list[ChatMessage]:
    """Các lượt gần nhất, bắt đầu bằng lời người dùng (không cắt giữa tool_calls và kết quả)."""
    tail = messages[-limit:]
    while tail and tail[0].role != "user":
        tail = tail[1:]
    return tail or messages[-1:]


def build_qa_graph(
    host: HostClient,
    toolbox: ToolBox,
    *,
    max_steps: int = MAX_STEPS,
    timeout: float = TIMEOUT_S,
) -> StateGraph:
    specs = tool_specs()
    ctx = toolbox.ctx
    whole_doc = ClauseItem(
        clause_id="all",
        title="",
        paragraph_ids=[p.paragraph_id for p in ctx.paragraphs] or ["p0000"],
        text="",
    )
    clause_of = {pid: c.clause_id for c in ctx.clauses for pid in c.paragraph_ids}

    def remaining(s: QAState) -> float:
        return timeout - (time.time() - s.get("started", time.time()))

    async def model(s: QAState) -> dict:
        left = remaining(s)
        if left <= 0:
            return {}
        request = ChatRequest(meta=ctx.meta, messages=trim_history(s["messages"]), tools=specs)
        try:
            response = await asyncio.wait_for(host.chat(request), left)
        except (HostUnauthorized, HostVersionMismatch):
            raise
        except TimeoutError:
            return {}
        except HostError as exc:
            msg = ChatMessage(role="assistant", content=f"Không gọi được máy chủ suy luận: {exc}")
            return {
                "messages": [msg],
                "answer": QAAnswer(text=msg.content, steps=s.get("steps", 0), gave_up=True),
            }
        return {"messages": [response.message]}

    def after_model(s: QAState) -> str:
        if s.get("answer") is not None:
            return END
        last = s["messages"][-1]
        if last.role != "assistant" or remaining(s) <= 0:
            return "give_up"
        return "tools" if last.tool_calls else "verify"

    async def tools(s: QAState) -> dict:
        calls = s["messages"][-1].tool_calls
        steps = s.get("steps", 0)
        out: list[ChatMessage] = []
        used: list[str] = []
        for call in calls:
            if steps >= max_steps:
                break
            steps += 1
            used.append(call.name)
            if call.name == "ask_user":
                try:
                    q = AskUserArgs.model_validate(call.arguments).question
                except ValueError:
                    q = "Bạn có thể nói rõ hơn câu hỏi không?"
                reply = interrupt({"question": q})
                content = dump_result({"answer": str(reply)[:1000]})
            else:
                content = await toolbox.run(call)
            out.append(ChatMessage(role="tool", tool_name=call.name, content=content))
        return {"messages": out, "steps": steps, "tools_used": s.get("tools_used", []) + used}

    def after_tools(s: QAState) -> str:
        if s.get("steps", 0) >= max_steps or remaining(s) <= 0:
            return "give_up"
        return "model"

    def verify(s: QAState) -> dict:
        text = s["messages"][-1].content.strip()
        citations = []
        for raw in _QUOTE.findall(text):
            quote = strip_label(raw)
            v = toolbox.ctx.verifier.locate(quote, whole_doc, toolbox.by_id)
            citations.append(
                Citation(
                    quote=v.matched_text if v.verified else quote,
                    clause_id=clause_of.get(v.span.paragraph_id) if v.span else None,
                    span=v.span,
                    score=v.score,
                )
            )
        bad = [c.quote for c in citations if c.span is None]
        if bad and s.get("verify_retries", 0) < 1 and remaining(s) > 0:
            quoted = "; ".join(f"“{q[:120]}”" for q in bad[:4])
            feedback = ChatMessage(
                role="user",
                content=(
                    f"{FEEDBACK_PREFIX} Các trích dẫn sau không có nguyên văn trong hợp đồng: "
                    f"{quoted}. Hãy trích đúng nguyên văn từ kết quả công cụ, hoặc bỏ trích dẫn."
                )[:MAX_MESSAGE_CHARS],
            )
            return {"messages": [feedback], "verify_retries": 1}
        refs = _CLAUSE_REF.findall(text)
        for ref in refs:  # [c03] không kèm trích dẫn: vẫn cho bấm để nhảy tới điều khoản
            if ref in toolbox.clauses and all(c.clause_id != ref for c in citations):
                citations.append(Citation(quote="", clause_id=ref, span=None, score=0.0))
        answer = QAAnswer(
            text=text,
            citations=citations,
            steps=s.get("steps", 0),
            tools=s.get("tools_used", []),
        )
        return {"answer": answer}

    def after_verify(s: QAState) -> str:
        return END if s.get("answer") is not None else "model"

    def give_up(s: QAState) -> dict:
        text = (
            f"{GAVE_UP} trong giới hạn {max_steps} bước tra cứu / {int(timeout)} giây. "
            "Hãy hỏi cụ thể hơn (ví dụ nêu điều khoản hoặc nội dung cần xem)."
        )
        msg = ChatMessage(role="assistant", content=text)
        answer = QAAnswer(
            text=text, steps=s.get("steps", 0), tools=s.get("tools_used", []), gave_up=True
        )
        return {"messages": [msg], "answer": answer}

    g = StateGraph(QAState)
    g.add_node("model", model)
    g.add_node("tools", tools)
    g.add_node("verify", verify)
    g.add_node("give_up", give_up)
    g.add_edge(START, "model")
    g.add_conditional_edges("model", after_model, ["tools", "verify", "give_up", END])
    g.add_conditional_edges("tools", after_tools, ["model", "give_up"])
    g.add_conditional_edges("verify", after_verify, ["model", END])
    g.add_edge("give_up", END)
    return g


class QAAgent:
    """Hỏi đáp nhiều lượt về một phiên rà soát. Một đối tượng dùng trong một vòng lặp asyncio."""

    def __init__(
        self,
        host: HostClient,
        ctx: ToolContext,
        *,
        checkpointer: BaseCheckpointSaver | None = None,
        thread_id: str = "qa:local",
        max_steps: int = MAX_STEPS,
        timeout: float = TIMEOUT_S,
    ):
        self.host = host
        self.toolbox = ToolBox(ctx)
        self.max_steps = max_steps
        # mỗi lần gọi công cụ = 2 bước của đồ thị (model + tools); thêm chỗ cho verify/give_up
        self._config = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": 2 * max_steps + 8,
        }
        self.graph = build_qa_graph(
            host, self.toolbox, max_steps=max_steps, timeout=timeout
        ).compile(checkpointer=checkpointer or InMemorySaver(serde=make_serializer()))

    @staticmethod
    def _outcome(out: dict) -> QAOutcome:
        pending = out.get("__interrupt__")
        if pending:
            value = pending[0].value
            return QAOutcome(
                question=value.get("question") if isinstance(value, dict) else str(value)
            )
        return QAOutcome(answer=out.get("answer"))

    async def waiting_question(self) -> str | None:
        """Câu agent đang chờ người dùng trả lời (kể cả sau khi mở lại ứng dụng)."""
        snapshot = await self.graph.aget_state(self._config)
        for task in snapshot.tasks:
            for itr in task.interrupts:
                value = itr.value
                return value.get("question") if isinstance(value, dict) else str(value)
        return None

    async def ask(self, question: str) -> QAOutcome:
        question = question.strip()[: MAX_MESSAGE_CHARS - 100]
        if await self.waiting_question() is not None:
            return await self.reply(question)
        state: QAState = {
            "messages": [ChatMessage(role="user", content=question)],
            "steps": 0,
            "tools_used": [],
            "started": time.time(),
            "verify_retries": 0,
            "answer": None,
        }
        return self._outcome(await self.graph.ainvoke(state, self._config))

    async def reply(self, text: str) -> QAOutcome:
        # thời gian người dùng suy nghĩ không tính vào giới hạn 120 giây của câu hỏi
        command = Command(resume=text.strip(), update={"started": time.time()})
        out = await self.graph.ainvoke(command, self._config)
        return self._outcome(out)

    async def history(self) -> list[ChatMessage]:
        snapshot = await self.graph.aget_state(self._config)
        return list(snapshot.values.get("messages", [])) if snapshot.values else []
