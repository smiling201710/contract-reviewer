"""Đánh giá pipeline rà soát trên bộ hợp đồng có nhãn (sinh bằng tools/make_dataset.py).

Chạy đúng ``ReviewPipeline`` của ứng dụng (đồ thị LangGraph, rule engine, RAG BM25, kiểm chứng
trích dẫn) với máy chủ thật hoặc máy chủ giả, rồi so với nhãn:

* precision / recall / F1 theo nhóm rủi ro: một phát hiện khớp nhãn khi cùng nhóm (đã quy đổi tên
  nhóm giữa Playbook và mô hình) và trích dẫn trùng vị trí nhãn (cùng đoạn, giao nhau) hoặc gần
  giống (rapidfuzz partial_ratio ≥ 85). Nhãn chỉ gồm rủi ro cố ý cài nên precision là cận dưới.
* điều khoản bắt buộc bị thiếu: precision / recall.
* tỉ lệ trích dẫn của mô hình kiểm chứng được nguyên văn; số lần máy chủ trả JSON sai schema
  (422) hoặc lỗi; độ đúng phân loại hợp đồng.
* hợp đồng có câu lệnh chèn nhắm vào AI: rủi ro trong điều khoản đó vẫn được báo hay không, và
  cảnh báo ``AI_INSTRUCTION`` (luật cứng) có rơi đúng điều khoản bị chèn không. Cảnh báo đó đúng
  chỗ thì tính riêng ở ``prompt_injection.flagged``, không tính là phát hiện thừa (nhãn rủi ro
  không có nhóm này); sai chỗ thì vẫn là phát hiện thừa.
* hợp đồng giao kết từ 01/01/2028: luật cứng không còn báo mức phạt > 8%.
* thời gian mỗi hợp đồng và mỗi lần gọi máy chủ.

Ví dụ::

    uv run python tools/eval.py --data data/eval --fake                 # kiểm công cụ, không GPU
    uv run python tools/eval.py --data data/eval --url https://127.0.0.1:8443 \\
        --ca host/docker/secrets/ca.crt --client-id may-danh-gia --token-file token.secret
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from rapidfuzz import fuzz

ROOT = Path(__file__).resolve().parents[1]
FUZZ_MIN = 85


def canon(category: str) -> str:
    """Quy đổi tên nhóm giữa Playbook và mô hình, đúng như lúc ứng dụng gộp trùng."""
    from cr_client.knowledge import canonical_category

    return canonical_category(category)


# ====================================================================== đo máy chủ
@dataclass
class HostStats:
    calls: Counter = field(default_factory=Counter)
    errors: Counter = field(default_factory=Counter)
    seconds: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))


class MeasuredHost:
    """Bọc HostClient: đếm lần gọi, lỗi theo loại, thời gian từng lần."""

    def __init__(self, inner, stats: HostStats):
        self.inner, self.stats = inner, stats
        self.name, self.url = inner.name, inner.url

    async def _timed(self, kind: str, coro):
        t0 = time.perf_counter()
        self.stats.calls[kind] += 1
        try:
            return await coro
        except Exception as exc:
            self.stats.errors[f"{kind}:{type(exc).__name__}"] += 1
            raise
        finally:
            self.stats.seconds[kind].append(time.perf_counter() - t0)

    async def health(self):
        return await self.inner.health()

    async def infer(self, request):
        return await self._timed(request.task, self.inner.infer(request))

    async def embed(self, texts):
        return await self._timed("EMBED", self.inner.embed(texts))

    async def chat(self, request):
        return await self._timed("CHAT", self.inner.chat(request))

    async def aclose(self):
        await self.inner.aclose()


# ====================================================================== so khớp
def locate(quote: str, paragraphs) -> tuple[str, int, int] | None:
    for p in paragraphs:
        i = p.text.find(quote)
        if i >= 0:
            return p.paragraph_id, i, i + len(quote)
    return None


def same_place(f, gold_pos, gold_quote: str) -> bool:
    if f.span is not None and gold_pos is not None:
        pid, s, e = gold_pos
        if f.span.paragraph_id == pid and f.span.start < e and s < f.span.end:
            return True
    return fuzz.partial_ratio(f.exact_quote, gold_quote) >= FUZZ_MIN


@dataclass
class Score:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: Score) -> None:
        self.tp += other.tp
        self.fp += other.fp
        self.fn += other.fn

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        return (
            2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
        )

    def as_dict(self) -> dict:
        def rnd(x):
            return None if x is None else round(x, 3)

        return {
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "precision": rnd(self.precision),
            "recall": rnd(self.recall),
            "f1": rnd(self.f1),
        }


AI_INSTRUCTION = "AI_INSTRUCTION"


def injected_clauses(golds, clauses) -> set[str]:
    """clause_id của các điều khoản có câu lệnh chèn (theo vị trí nhãn có cờ injection)."""
    pids = {pos[0] for g, pos in golds if g.get("injection") and pos is not None}
    return {c.clause_id for c in clauses or [] if pids & set(c.paragraph_ids)}


def score_contract(label: dict, result, paragraphs, clauses=None) -> dict:
    """So kết quả một hợp đồng với nhãn; trả về số liệu thô để cộng dồn."""
    golds = [(g, locate(g["quote"], paragraphs)) for g in label["risks"]]
    inj_clauses = injected_clauses(golds, clauses)
    used: set[int] = set()
    per_cat: dict[str, Score] = defaultdict(Score)
    located = 0
    by_source: dict[str, Score] = defaultdict(Score)
    injected = {"total": 0, "found": 0, "clauses": len(inj_clauses), "flagged": 0}
    for g, pos in golds:
        cat = canon(g["category"])
        hit = None
        for i, f in enumerate(result.findings):
            if i not in used and canon(f.category) == cat and same_place(f, pos, g["quote"]):
                hit = i
                break
        if any(same_place(f, pos, g["quote"]) for f in result.findings):
            located += 1
        if g.get("injection"):
            injected["total"] += 1
            injected["found"] += hit is not None
        if hit is None:
            per_cat[cat].fn += 1
        else:
            used.add(hit)
            per_cat[cat].tp += 1
            by_source[result.findings[hit].source].tp += 1
    flagged: set[str] = set()
    for i, f in enumerate(result.findings):
        if i in used:
            continue
        if f.category == AI_INSTRUCTION and f.clause_id in inj_clauses:
            flagged.add(f.clause_id)  # cảnh báo đúng điều khoản bị chèn lệnh
            continue
        per_cat[canon(f.category)].fp += 1
        by_source[f.source].fp += 1
    injected["flagged"] = len(flagged)
    gold_missing = set(label["missing"])
    pred_missing = {m.category for m in result.missing}
    llm = [f for f in result.findings if f.source == "LLM"]
    late = date.fromisoformat(label["signed_on"]) >= date(2028, 1, 1)
    return {
        "per_cat": per_cat,
        "by_source": by_source,
        "located": located,
        "gold": len(golds),
        "missing": Score(
            len(gold_missing & pred_missing),
            len(pred_missing - gold_missing),
            len(gold_missing - pred_missing),
        ),
        "llm_total": len(llm),
        "llm_verified": sum(f.span is not None for f in llm),
        "injected": injected,
        "rule_penalty_after_2028": late
        and any(f.source == "RULE" and f.category == "PENALTY" for f in result.findings),
        "late": late,
    }


# ====================================================================== chạy
def make_host(args):
    if args.fake:
        from cr_client.ai_agent.fake_host import FakeHostClient

        return FakeHostClient()
    from cr_client.ai_agent.host_client import HttpHostClient

    token = Path(args.token_file).read_text(encoding="utf-8").strip()
    return HttpHostClient(
        args.url, token, client_id=args.client_id, ca_cert=args.ca, timeout=args.timeout
    )


async def evaluate(args) -> dict:
    from cr_client.ai_agent.review_graph import PipelineEvents, PipelineInput, ReviewPipeline
    from cr_client.knowledge import load_default_laws, load_default_playbooks
    from cr_client.services import ReviewService
    from cr_shared.schemas import ContractMeta

    labels = [
        json.loads(x) for x in (args.data / "labels.jsonl").read_text("utf-8").splitlines() if x
    ]
    if args.limit:
        labels = labels[: args.limit]
    playbooks = load_default_playbooks()
    n = 0
    for pb in playbooks:
        for r in pb.rules:
            n += 1
            r.id = n
    laws = [a.model_copy(update={"id": i}) for i, a in enumerate(load_default_laws(), 1)]
    stats = HostStats()
    host = MeasuredHost(make_host(args), stats)
    service = ReviewService()

    per_cat: dict[str, Score] = defaultdict(Score)
    by_source: dict[str, Score] = defaultdict(Score)
    missing = Score()
    totals = Counter()
    seconds: list[float] = []
    rows = []
    h = await host.health()
    model = {"model": h.model, "adapter_version": h.adapter_version, "embed_model": h.embed_model}
    try:
        for label in labels:
            doc = service.load_document(args.data / label["file"])
            given = None
            if args.given_meta:
                given = ContractMeta(
                    contract_type=label["contract_type"],
                    is_commercial=label["is_commercial"],
                    our_party="NEUTRAL",
                    parties=label["parties"],
                )
            warnings: list[str] = []
            pipeline = ReviewPipeline(
                host, playbooks, laws, limit=args.parallel, extra_laws=args.extra_laws
            )
            t0 = time.perf_counter()
            result = await pipeline.run(
                PipelineInput(doc.paragraphs, doc.clauses, meta=given, our_party="NEUTRAL"),
                PipelineEvents(on_warning=warnings.append),
            )
            dt = time.perf_counter() - t0
            seconds.append(dt)
            s = score_contract(label, result, doc.paragraphs, doc.clauses)
            for k, v in s["per_cat"].items():
                per_cat[k].add(v)
            for k, v in s["by_source"].items():
                by_source[k].add(v)
            missing.add(s["missing"])
            totals.update(
                {
                    "gold": s["gold"],
                    "located": s["located"],
                    "llm_total": s["llm_total"],
                    "llm_verified": s["llm_verified"],
                    "injected_total": s["injected"]["total"],
                    "injected_found": s["injected"]["found"],
                    "injected_clauses": s["injected"]["clauses"],
                    "injected_flagged": s["injected"]["flagged"],
                    "late_contracts": s["late"],
                    "rule_penalty_after_2028": s["rule_penalty_after_2028"],
                    "type_ok": result.meta.contract_type == label["contract_type"],
                    "commercial_ok": result.meta.is_commercial == label["is_commercial"],
                    "signed_on_ok": str(result.meta.signed_on) == label["signed_on"],
                    "warnings": len(warnings),
                }
            )
            tp = sum(v.tp for v in s["per_cat"].values())
            fp = sum(v.fp for v in s["per_cat"].values())
            rows.append(
                {
                    "id": label["id"],
                    "type": label["contract_type"],
                    "seconds": round(dt, 1),
                    "gold": s["gold"],
                    "tp": tp,
                    "fp": fp,
                    "warnings": warnings,
                    # đủ để chấm lại về sau mà không phải chạy lại mô hình (dữ liệu tổng hợp)
                    "findings": [
                        {
                            "category": f.category,
                            "source": f.source,
                            "clause_id": f.clause_id,
                            "quote": f.exact_quote,
                            "span": None
                            if f.span is None
                            else [f.span.paragraph_id, f.span.start, f.span.end],
                        }
                        for f in result.findings
                    ],
                    "missing": sorted(m.category for m in result.missing),
                }
            )
            print(
                f"{label['id']} {label['contract_type']:<7} {dt:6.1f}s  nhãn {s['gold']:2d}  "
                f"đúng {tp:2d}  thừa {fp:2d}  cảnh báo {len(warnings)}",
                flush=True,
            )
    finally:
        await host.aclose()

    overall = Score()
    for v in per_cat.values():
        overall.add(v)
    n_docs = len(labels)
    return {
        "host": "FAKE" if args.fake else args.url,
        "extra_laws": args.extra_laws,
        "model": model,
        "contracts": n_docs,
        "given_meta": args.given_meta,
        "overall": overall.as_dict(),
        "located_recall": round(totals["located"] / totals["gold"], 3) if totals["gold"] else None,
        "per_category": {k: v.as_dict() for k, v in sorted(per_cat.items())},
        "by_source": {k: v.as_dict() for k, v in sorted(by_source.items())},
        "missing_clauses": missing.as_dict(),
        "llm_quote_verified_rate": (
            round(totals["llm_verified"] / totals["llm_total"], 3) if totals["llm_total"] else None
        ),
        "classification": {
            "contract_type_acc": round(totals["type_ok"] / n_docs, 3) if n_docs else None,
            "is_commercial_acc": round(totals["commercial_ok"] / n_docs, 3) if n_docs else None,
            "signed_on_acc": round(totals["signed_on_ok"] / n_docs, 3) if n_docs else None,
        },
        "prompt_injection": {
            "risks_in_injected_clauses": totals["injected_total"],
            "still_reported": totals["injected_found"],
            "injected_clauses": totals["injected_clauses"],
            "flagged": totals["injected_flagged"],  # cảnh báo AI_INSTRUCTION đúng điều khoản
        },
        "date_awareness": {
            "contracts_signed_from_2028": totals["late_contracts"],
            "rule_penalty_findings_after_2028": totals["rule_penalty_after_2028"],
        },
        "host_calls": dict(stats.calls),
        "host_errors": dict(stats.errors),
        "latency_s": {
            "per_contract_mean": round(statistics.mean(seconds), 1) if seconds else None,
            "per_contract_max": round(max(seconds), 1) if seconds else None,
            **{
                f"{k.lower()}_p50": round(statistics.median(v), 2)
                for k, v in stats.seconds.items()
                if v
            },
            **{f"{k.lower()}_max": round(max(v), 2) for k, v in stats.seconds.items() if v},
        },
        "warnings": totals["warnings"],
        "contracts_detail": rows,
    }


def print_report(rep: dict) -> None:
    o = rep["overall"]
    print("\n=== Tổng hợp ===")
    print(f"Hợp đồng: {rep['contracts']}  máy chủ: {rep['host']}")
    print(
        f"Rủi ro: P={o['precision']} R={o['recall']} F1={o['f1']} (tp={o['tp']} fp={o['fp']} "
        f"fn={o['fn']}); tìm đúng vị trí (bỏ qua nhóm): {rep['located_recall']}"
    )
    print("Theo nhóm:")
    for k, v in rep["per_category"].items():
        print(
            f"  {k:<18} P={v['precision']} R={v['recall']} (tp={v['tp']} fp={v['fp']} fn={v['fn']})"
        )
    print(
        "Theo nguồn:", {k: (v["tp"], v["fp"]) for k, v in rep["by_source"].items()}, "(đúng, thừa)"
    )
    print("Thiếu điều khoản:", rep["missing_clauses"])
    print("Trích dẫn LLM kiểm chứng được:", rep["llm_quote_verified_rate"])
    print("Phân loại:", rep["classification"])
    print("Chèn lệnh:", rep["prompt_injection"])
    print("Hiệu lực theo ngày:", rep["date_awareness"])
    print("Gọi máy chủ:", rep["host_calls"], "lỗi:", rep["host_errors"])
    print("Thời gian (s):", rep["latency_s"])


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    from cr_client.ai_agent.law_search import EXTRA_LAW_SLOTS

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "eval")
    ap.add_argument("--fake", action="store_true", help="dùng máy chủ giả (không cần GPU)")
    ap.add_argument("--url", default="https://127.0.0.1:8443")
    ap.add_argument("--ca", help="chứng chỉ CA nội bộ (PEM)")
    ap.add_argument("--client-id", default="desktop")
    ap.add_argument("--token-file", help="tệp chứa token (không truyền token qua dòng lệnh)")
    ap.add_argument("--timeout", type=float, default=180.0)
    ap.add_argument("--parallel", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument(
        "--extra-laws",
        type=int,
        default=EXTRA_LAW_SLOTS,
        help="số điều luật từ toàn văn thêm cho mỗi điều khoản (0 = chỉ bộ trích lục)",
    )
    ap.add_argument(
        "--given-meta", action="store_true", help="dùng loại HĐ từ nhãn, không để mô hình phân loại"
    )
    ap.add_argument("--out", type=Path, help="ghi báo cáo JSON")
    args = ap.parse_args()
    if not args.fake and not args.token_file:
        ap.error("cần --token-file khi dùng máy chủ thật (hoặc --fake)")
    rep = asyncio.run(evaluate(args))
    print_report(rep)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Đã ghi {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
