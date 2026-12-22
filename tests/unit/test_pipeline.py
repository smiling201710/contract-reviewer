import asyncio
import time
from datetime import date

import pytest
from cr_client.ai_agent.fake_host import HALLUCINATED_QUOTE, FakeHostClient
from cr_client.ai_agent.host_client import HostBadOutput, HostUnauthorized, HostUnavailable
from cr_client.ai_agent.pipeline import PipelineEvents, PipelineInput, ReviewPipeline
from cr_shared.schemas import ContractMeta

from tests.conftest import load


def make(storage, host, **kw):
    return ReviewPipeline(
        host,
        storage.playbooks.list(),
        storage.laws.list(),
        vectors=storage.vectors,
        cache=kw.pop("cache", None),
        **kw,
    )


def run(pipeline, name, meta=None, events=None):
    paras, clauses = load(name)
    return asyncio.run(pipeline.run(PipelineInput(paras, clauses, meta, "A"), events))


@pytest.mark.parametrize(
    ("name", "ctype", "commercial", "n_rule", "missing"),
    [
        ("hd_dich_vu", "SERVICE", True, 6, ["FORCE_MAJEURE", "DISPUTE"]),
        ("hd_mua_ban", "SALE", True, 2, ["WARRANTY"]),
        ("hd_lao_dong", "LABOR", False, 3, ["SOCIAL_INSURANCE"]),
    ],
)
def test_end_to_end_with_fake_host(storage, name, ctype, commercial, n_rule, missing):
    host = FakeHostClient()
    seen = {"stages": [], "findings": [], "meta": None}
    ev = PipelineEvents(
        on_stage=seen["stages"].append,
        on_findings=seen["findings"].extend,
        on_meta=lambda m: seen.__setitem__("meta", m),
    )
    r = run(make(storage, host), name, events=ev)
    assert (r.meta.contract_type, r.meta.is_commercial, r.meta.our_party) == (
        ctype,
        commercial,
        "A",
    )
    assert seen["meta"] == r.meta
    assert sum(f.source == "RULE" for f in r.findings) == n_rule
    assert [m.category for m in r.missing] == missing
    assert r.model == "fake-rules-v1" and r.prompt_version == "fake-1" and r.playbook_version == 1
    assert r.warnings == []
    assert {f.finding_id for f in seen["findings"]} == {
        f.finding_id for f in r.findings
    }  # đã stream đủ
    assert (
        seen["stages"][0] == "Kiểm tra máy chủ suy luận"
        and "Rà soát từng điều khoản" in seen["stages"]
    )
    # mỗi yêu cầu chỉ chứa 1 điều khoản và ≤ 6 mục ngữ cảnh; không bao giờ gửi cả hợp đồng
    paras, clauses = load(name)
    full = "\n".join(p.text for p in paras)
    for req in host.calls:
        assert len(req.context) <= 6
        assert req.clause is None or len(req.clause.text) < len(full)
    audits = [c for c in host.calls if c.task == "AUDIT_CLAUSE"]
    assert len(audits) == sum(1 for c in clauses if c.clause_id != "c00")
    assert all(req.context for req in audits)  # RAG luôn có ngữ cảnh


def test_llm_adds_what_rules_miss_and_rule_wins_overlap(storage):
    r = run(make(storage, FakeHostClient()), "hd_dich_vu")
    llm = [f for f in r.findings if f.source == "LLM"]
    assert [f.category for f in llm] == ["CONFIDENTIALITY"]  # luật cứng không bắt "01 năm"
    assert llm[0].span is not None and llm[0].match_score == 100
    # phạt 15%: cả luật cứng và "mô hình" đều thấy -> chỉ giữ bản của luật cứng
    assert [f.source for f in r.findings if f.category == "PENALTY"] == ["RULE"]
    assert [f.risk_level for f in r.findings][:2] == ["HIGH", "HIGH"]  # sắp theo mức


def test_noisy_quotes_are_aligned_back_to_the_text(storage):
    host = FakeHostClient(quote_noise=True)
    r = run(
        make(storage, host, confirm_missing=False),
        "hd_dich_vu",
        ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A"),
    )
    conf = next(f for f in r.findings if f.category == "CONFIDENTIALITY")
    assert conf.span is not None and 90 <= conf.match_score < 100
    assert (
        conf.exact_quote == 'bí mật "thông tin mật" trong thời hạn 01 năm'
    )  # nguyên văn, không phải bản lỗi


def test_hallucinated_quote_triggers_one_retry_then_dropped(storage):
    host = FakeHostClient(hallucinate=True)
    r = run(make(storage, host), "hd_mua_ban")
    assert HALLUCINATED_QUOTE not in [f.exact_quote for f in r.findings]
    audits = [c for c in host.calls if c.task == "AUDIT_CLAUSE"]
    retries = [c for c in audits if c.retry_feedback]
    assert len(retries) == len(audits) / 2  # mỗi điều khoản hỏi lại đúng 1 lần
    assert all(HALLUCINATED_QUOTE in c.retry_feedback for c in retries)


def test_persistent_hallucination_is_kept_but_unverified(storage):
    r = run(make(storage, FakeHostClient(hallucinate="always")), "hd_mua_ban")
    fake = [f for f in r.findings if f.exact_quote == HALLUCINATED_QUOTE]
    assert len(fake) == 1  # trùng nguyên văn giữa các điều khoản -> gộp
    assert fake[0].span is None and fake[0].match_score < 90


def test_host_down_falls_back_to_rules_only(storage):
    host = FakeHostClient(fail_health=True)
    warnings = []
    r = run(make(storage, host), "hd_dich_vu", events=PipelineEvents(on_warning=warnings.append))
    assert r.model == "rule-engine-only" and host.calls == []
    assert {f.source for f in r.findings} == {"RULE"}
    assert r.meta.contract_type == "SERVICE"  # nhận diện theo từ khóa
    assert [m.category for m in r.missing] == ["FORCE_MAJEURE", "DISPUTE"]
    assert len(warnings) == 1 and "luật cứng" in warnings[0] and r.warnings == warnings


def test_unauthorized_stops_the_run(storage):
    class Unauthorized(FakeHostClient):
        async def health(self):
            raise HostUnauthorized("Token không hợp lệ")

    with pytest.raises(HostUnauthorized):
        run(make(storage, Unauthorized()), "hd_dich_vu")


def test_bad_output_on_one_clause_is_a_warning(storage):
    class Flaky(FakeHostClient):
        async def infer(self, request):
            if request.task == "AUDIT_CLAUSE" and "Bảo mật" in request.clause.title:
                raise HostBadOutput("JSON sai lược đồ")
            return await super().infer(request)

    r = run(make(storage, Flaky()), "hd_dich_vu")
    assert any("Điều 8. Bảo mật" in w for w in r.warnings)
    assert "CONFIDENTIALITY" not in {f.category for f in r.findings}
    assert len([f for f in r.findings if f.source == "RULE"]) == 6


def test_embedding_failure_falls_back_to_bm25(storage):
    class NoEmbed(FakeHostClient):
        async def embed(self, texts):
            raise HostUnavailable("embed lỗi")

    r = run(make(storage, NoEmbed()), "hd_dich_vu")
    assert any("BM25" in w for w in r.warnings)
    assert any(f.source == "LLM" for f in r.findings)


def test_concurrency_limit_and_parallel_speedup(storage):
    class Counting(FakeHostClient):
        active = peak = 0

        async def infer(self, request):
            if request.task != "AUDIT_CLAUSE":
                return await super().infer(request)
            Counting.active += 1
            Counting.peak = max(Counting.peak, Counting.active)
            try:
                return await super().infer(request)
            finally:
                Counting.active -= 1

    t0 = time.monotonic()
    run(make(storage, Counting(latency=0.2), limit=3), "hd_dich_vu")  # 9 điều khoản, 3 song song
    elapsed = time.monotonic() - t0
    assert Counting.peak == 3
    assert elapsed < 9 * 0.2 * 0.6  # nhanh hơn chạy tuần tự rõ rệt


def test_cache_avoids_second_inference(storage):
    first = FakeHostClient()
    r1 = run(make(storage, first, cache=storage.cache), "hd_dich_vu")
    second = FakeHostClient()
    r2 = run(make(storage, second, cache=storage.cache), "hd_dich_vu")
    assert first.calls and second.calls == []
    assert [f.exact_quote for f in r1.findings] == [f.exact_quote for f in r2.findings]


def test_cancel_propagates(storage):
    host = FakeHostClient(latency=5)
    paras, clauses = load("hd_dich_vu")

    async def main():
        task = asyncio.create_task(make(storage, host).run(PipelineInput(paras, clauses)))
        await asyncio.sleep(0.3)
        t0 = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.monotonic() - t0

    assert asyncio.run(main()) < 0.2


def test_given_meta_skips_classification(storage):
    host = FakeHostClient()
    meta = ContractMeta(contract_type="SALE", is_commercial=False, our_party="B")
    r = run(make(storage, host), "hd_dich_vu", meta)
    # người dùng chọn sẵn loại HĐ; ngày giao kết vẫn đọc từ phần mở đầu
    assert r.meta == meta.model_copy(update={"signed_on": date(2026, 12, 1)})
    assert not any(c.task == "CLASSIFY" for c in host.calls)
    assert "PENALTY" not in {
        f.category for f in r.findings if f.source == "RULE"
    }  # dân sự: không áp 8%
