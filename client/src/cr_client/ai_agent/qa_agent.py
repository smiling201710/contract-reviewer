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
import contextlib
import json
import operator
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Annotated, TypedDict

from cr_shared.schemas import (
    MAX_CHAT_MESSAGES,
    MAX_MESSAGE_CHARS,
    ChatKnowledge,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    ClauseItem,
    Span,
    ToolCall,
)
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict

from .checkpoint import make_serializer
from .direct_qa import ANSWER_TOKENS, DIRECT_TOOLS, build_knowledge, direct_history, history_budget
from .host_client import (
    HostBadOutput,
    HostClient,
    HostError,
    HostRequestError,
    HostUnauthorized,
    HostVersionMismatch,
)
from .tools import AskUserArgs, ToolBox, ToolContext, dump_result, tool_specs
from .verifier import strip_label

MAX_STEPS = 8
TIMEOUT_S = 120.0
FEEDBACK_PREFIX = "[Kiểm chứng]"
GAVE_UP = "Chưa đủ căn cứ để trả lời"

# Ngữ cảnh máy chủ là 8192 token, gồm cả lời dặn, mô tả công cụ và 1024 token trả lời. Gửi quá thì
# Ollama lặng lẽ bỏ phần đầu hội thoại (mất cả câu hỏi), nên client tự lược kết quả công cụ cũ.
MAX_HISTORY_CHARS = 13000
DROPPED = json.dumps(
    {"note": "Kết quả cũ đã lược bớt vì hội thoại dài; gọi lại công cụ nếu cần."},
    ensure_ascii=False,
)

_QUOTE = re.compile(r"[“\"]([^”\"]{8,400})[”\"]")
_ARTICLE = re.compile(r"\bđiều\s+(\d{1,3})\b", re.IGNORECASE)
_CLAUSE_REF = re.compile(r"\[(c\d{2,3})\]")


_LAW_MENTION = re.compile(r"Bộ luật|Luật [A-ZĐ]|pháp luật|(?:trái|đúng|theo) luật", re.IGNORECASE)
_LAW_ARTICLES = re.compile(
    r"(Điều \d+(?:(?:, | và |, Điều | và Điều )\d+)*)[^.;\n]{0,40}?Luật(?: \w+){0,3}",
    re.I,
)
_LAW_QUESTION = re.compile(r"(?<!kỷ )\bluật\b", re.IGNORECASE)
_REAUDIT = re.compile(r"\brà soát lại\b", re.IGNORECASE)  # việc của công cụ, không phải đọc hiểu
_INNER_REF = re.compile(r"[ \t]*\[(?:rule|law):[^\]\n]*\]")


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).lower().split())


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
    partial: list[str] = []  # phần tài liệu liên quan mà mô hình chưa đọc hết khi trả lời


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


@dataclass
class _Direct:
    """Phần đọc sẵn cho câu hỏi hiện tại; ``knowledge`` None: mô hình tự tra bằng công cụ."""

    knowledge: ChatKnowledge | None = None
    budget: int = 0
    context: int = 0
    sources: str = ""  # luật + Playbook, để nhận ra trích dẫn không phải từ hợp đồng


def _size(messages: list[ChatMessage]) -> int:
    return sum(len(m.content) + sum(len(str(c.arguments)) for c in m.tool_calls) for m in messages)


def _turn_start(messages: list[ChatMessage]) -> int:
    """Vị trí câu hỏi hiện tại của người dùng (bỏ qua lời nhắc kiểm chứng do client chèn)."""
    return max(
        (
            i
            for i, m in enumerate(messages)
            if m.role == "user" and not m.content.startswith(FEEDBACK_PREFIX)
        ),
        default=0,
    )


def trim_history(
    messages: list[ChatMessage],
    limit: int = MAX_CHAT_MESSAGES,
    max_chars: int = MAX_HISTORY_CHARS,
) -> list[ChatMessage]:
    """Các lượt gần nhất, bắt đầu bằng lời người dùng (không cắt giữa tool_calls và kết quả).

    Dài quá ``max_chars``: bỏ các lượt hỏi cũ trước, rồi lược kết quả công cụ cũ nhất của lượt hiện
    tại. Câu hỏi hiện tại và kết quả công cụ mới nhất luôn được giữ.
    """
    tail = messages[-limit:]
    while tail and tail[0].role != "user":
        tail = tail[1:]
    tail = list(tail) or messages[-1:]
    while _size(tail) > max_chars and _turn_start(tail) > 0:
        tail = tail[1:]
        while tail[0].role != "user":
            tail = tail[1:]
    newest = max((i for i, m in enumerate(tail) if m.role == "tool"), default=-1)
    for i, m in enumerate(tail):
        if _size(tail) <= max_chars:
            break
        if m.role == "tool" and i != newest and len(m.content) > len(DROPPED):
            tail[i] = m.model_copy(update={"content": DROPPED})
    return tail


def _results(messages: list[ChatMessage]) -> list[tuple[str, dict]]:
    out = []
    for m in messages:
        if m.role == "tool" and m.tool_name:
            try:
                data = json.loads(m.content)
            except ValueError:
                continue
            if isinstance(data, dict):
                out.append((m.tool_name, data))
    return out


def unread_parts(messages: list[ChatMessage]) -> list[str]:
    """Phần tài liệu của câu hỏi hiện tại mà mô hình không thấy lúc viết câu trả lời: điều khoản dài
    mới đọc một phần, danh sách rủi ro bị rút ngắn, hoặc kết quả đã lược vì hội thoại quá dài."""
    turn = messages[_turn_start(messages) :]
    sent = trim_history(messages)
    seen: dict[str, set[int]] = {}
    for name, r in _results(sent[_turn_start(sent) :]):
        if name == "get_clause" and "text" in r:
            seen.setdefault(r["clause_id"], set()).add(r.get("part", 1))
    notes: dict[str, str] = {}
    for name, r in _results(turn):
        if name == "get_clause" and "text" in r:
            total, got = r.get("parts", 1), seen.get(r["clause_id"], set())
            if len(got) < total:
                read = ", ".join(map(str, sorted(got)))
                notes[r["clause_id"]] = (
                    f"{r['title'] or r['clause_id']}: đọc phần {read} trên tổng số {total} phần"
                    if got
                    else f"{r['title'] or r['clause_id']}: nội dung đã bị lược khi trả lời"
                )
        elif name == "list_findings" and len(r.get("findings", [])) < r.get("total", 0):
            notes["findings"] = f"Danh sách rủi ro: xem {len(r['findings'])}/{r['total']} mục"
    return list(notes.values())


def named_clauses(question: str, clauses: list[ClauseItem]) -> list[str]:
    """Mã các điều khoản mà người dùng gọi tên ("Điều 5") trong câu hỏi."""
    wanted = {int(n) for n in _ARTICLE.findall(question)}
    out = []
    for c in clauses:
        m = _ARTICLE.match(c.title)
        if m and int(m[1]) in wanted:
            out.append(c.clause_id)
    return out


def next_lookup(
    messages: list[ChatMessage], tools_used: list[str], clauses: list[ClauseItem]
) -> ToolCall | None:
    """Việc tra cứu còn thiếu trước khi nhận câu trả lời; None nếu đã đủ.

    Mô hình hay kết luận "hợp đồng không có" khi chưa tìm, dừng ở phần đầu của điều khoản dài, hoặc
    trả lời theo đoạn trích tìm kiếm mà chưa đọc điều khoản. Khi đó client tự tra tiếp rồi mới cho
    mô hình trả lời lại.
    """
    turn = messages[_turn_start(messages) :]
    named = named_clauses(turn[0].content, clauses)
    if not tools_used and not named:
        return ToolCall(name="search_clauses", arguments={"query": turn[0].content[:300]})
    read: dict[str, tuple[set[int], int]] = {}
    for name, r in _results(turn):
        if name == "get_clause" and "text" in r:
            got, _ = read.setdefault(r["clause_id"], (set(), r.get("parts", 1)))
            got.add(r.get("part", 1))
    for cid, (got, total) in read.items():
        left = [n for n in range(1, total + 1) if n not in got]
        if left:
            return ToolCall(name="get_clause", arguments={"clause_id": cid, "part": left[0]})
    if (
        set(tools_used) == {"search_clauses"} and not named
    ):  # mới xem đoạn trích của kết quả tìm kiếm: đọc điều khớp nhất
        hits = [r["results"] for name, r in _results(turn) if name == "search_clauses"]
        named = [h[0]["clause_id"] for h in hits if h][:1]
    for cid in named:
        if cid not in read:
            return ToolCall(name="get_clause", arguments={"clause_id": cid})
    return None


def missing_law_lookup(question: str, answer: str, known: set[str]) -> ToolCall | None:
    """Câu trả lời nói về luật mà không dựa vào điều luật nào đã có sẵn: tra toàn văn trước đã.

    Nếu không, mô hình hay nêu theo trí nhớ (đã gặp: sai số ngày báo trước khi nghỉ việc).
    """
    if not _LAW_MENTION.search(answer) and not _LAW_QUESTION.search(question):
        return None
    cited = [(m[0], set(re.findall(r"\d+", m[1]))) for m in _LAW_ARTICLES.finditer(answer)]
    unknown = [text for text, numbers in cited if not numbers <= known]
    if cited and not unknown:
        return None
    return ToolCall(name="lookup_law", arguments={"query": ("; ".join(unknown) or question)[:300]})


def build_qa_graph(
    host: HostClient,
    toolbox: ToolBox,
    *,
    max_steps: int = MAX_STEPS,
    timeout: float = TIMEOUT_S,
    direct: _Direct | None = None,
) -> StateGraph:
    specs = tool_specs()
    direct = direct or _Direct()
    direct_specs = [t for t in specs if t.name in DIRECT_TOOLS]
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

    async def answer_directly(messages: list[ChatMessage]) -> ChatResponse | None:
        """Một bước với toàn văn hợp đồng; None: không vừa hoặc máy chủ từ chối, dùng cách cũ."""
        if direct.knowledge is None:
            return None
        history = direct_history(messages, _turn_start(messages), direct.budget, FEEDBACK_PREFIX)
        if history is not None:
            request = ChatRequest(
                meta=ctx.meta,
                knowledge=direct.knowledge,
                messages=history,
                tools=direct_specs,
                max_output_tokens=ANSWER_TOKENS,
            )
            try:
                response = await host.chat(request)
                if response.usage.prompt_tokens + ANSWER_TOKENS <= direct.context:
                    return response
            except (HostRequestError, HostBadOutput):
                pass
        direct.knowledge = None  # các bước sau của câu hỏi này cũng dùng cách cũ
        return None

    async def model(s: QAState) -> dict:
        left = remaining(s)
        if left <= 0:
            return {}
        try:
            response = await asyncio.wait_for(answer_directly(s["messages"]), left)
            if response is None:
                request = ChatRequest(
                    meta=ctx.meta, messages=trim_history(s["messages"]), tools=specs
                )
                response = await asyncio.wait_for(host.chat(request), max(1.0, remaining(s)))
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
        # chỉ tra thêm khi còn dư bước và thời gian, để không đánh mất câu trả lời đã có
        reading = direct.knowledge is not None  # đã có toàn văn, không cần tra thêm
        if not reading and s.get("steps", 0) + 1 < max_steps and remaining(s) > timeout / 2:
            call = next_lookup(s["messages"], s.get("tools_used", []), ctx.clauses)
            if call is not None:
                return {"messages": [ChatMessage(role="assistant", content="", tool_calls=[call])]}
        text = s["messages"][-1].content.strip()
        if reading and "lookup_law" not in s.get("tools_used", []) and remaining(s) > timeout / 2:
            question = s["messages"][_turn_start(s["messages"])].content
            known = {i.ref_id.rsplit("-", 1)[-1] for i in direct.knowledge.laws}
            call = missing_law_lookup(question, text, known)
            if call is not None:
                return {"messages": [ChatMessage(role="assistant", content="", tool_calls=[call])]}
        text = _INNER_REF.sub("", text).strip() or text  # mã nội bộ, người dùng không cần thấy
        citations = []
        for raw in _QUOTE.findall(text):
            quote = strip_label(raw)
            v = toolbox.ctx.verifier.locate(quote, whole_doc, toolbox.by_id)
            if not v.verified and reading and _norm(quote) in direct.sources:
                continue  # trích điều luật hoặc Playbook, không phải trích hợp đồng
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
            partial=unread_parts(s["messages"][:-1]),
        )
        return {"answer": answer}

    def after_verify(s: QAState) -> str:
        if s.get("answer") is not None:
            return END
        return "tools" if s["messages"][-1].tool_calls else "model"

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
    g.add_conditional_edges("verify", after_verify, ["model", "tools", END])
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
        self._direct = _Direct()
        self.host = host
        self.toolbox = ToolBox(ctx)
        self.max_steps = max_steps
        # mỗi lần gọi công cụ tối đa 3 bước của đồ thị (model, verify, tools); thêm chỗ cho give_up
        self._config = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": 3 * max_steps + 8,
        }
        self.graph = build_qa_graph(
            host, self.toolbox, max_steps=max_steps, timeout=timeout, direct=self._direct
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
        await self._prepare(question)
        state: QAState = {
            "messages": [ChatMessage(role="user", content=question)],
            "steps": 0,
            "tools_used": [],
            "started": time.time(),
            "verify_retries": 0,
            "answer": None,
        }
        return self._outcome(await self.graph.ainvoke(state, self._config))

    @property
    def read_whole_contract(self) -> bool:
        """Câu hỏi vừa rồi được trả lời khi có sẵn toàn văn hợp đồng (không phải tra từng điều)."""
        return self._direct.knowledge is not None

    async def _prepare(self, question: str) -> None:
        """Quyết định cho từng câu hỏi: đọc sẵn toàn văn nếu máy chủ hỗ trợ và hợp đồng vừa."""
        d = self._direct
        d.knowledge = None
        if not self.toolbox.ctx.full_context or _REAUDIT.search(question):
            return
        if getattr(self.host, "chat_context", None) is None:
            with contextlib.suppress(HostError):  # lỗi thật sẽ hiện ở lần gọi chat ngay sau đó
                await self.host.health()
        size = getattr(self.host, "chat_context", None)
        if not size:
            return
        box = self.toolbox
        knowledge = build_knowledge(box.ctx.clauses, box.rules, box.ctx.laws, box.ctx.meta)
        budget = history_budget(knowledge, size) if knowledge else None
        if budget is not None:
            d.knowledge, d.budget, d.context = knowledge, budget, size
            d.sources = _norm(" ".join(i.text for i in (*knowledge.laws, *knowledge.playbook)))

    async def reply(self, text: str) -> QAOutcome:
        # thời gian người dùng suy nghĩ không tính vào giới hạn 120 giây của câu hỏi
        command = Command(resume=text.strip(), update={"started": time.time()})
        out = await self.graph.ainvoke(command, self._config)
        return self._outcome(out)

    async def history(self) -> list[ChatMessage]:
        snapshot = await self.graph.aget_state(self._config)
        return list(snapshot.values.get("messages", [])) if snapshot.values else []
