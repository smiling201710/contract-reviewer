"""HttpHostClient + pipeline qua HTTP thật tới máy chủ giả trên 127.0.0.1."""

import asyncio

import pytest
from cr_client.ai_agent.host_client import HostUnauthorized, HttpHostClient
from cr_client.ai_agent.pipeline import PipelineInput, ReviewPipeline

from tests.conftest import load
from tools.fake_host_server import FakeHostServer


@pytest.fixture
def server():
    srv = FakeHostServer(port=0, token="dev-token", busy_first=2)
    srv.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def test_pipeline_over_http(server, storage):
    host = HttpHostClient(server.url, "dev-token", client_id="pc-test", backoff=0.01)
    pipeline = ReviewPipeline(
        host,
        storage.playbooks.list(),
        storage.laws.list(),
        vectors=storage.vectors,
        cache=storage.cache,
    )
    paras, clauses = load("hd_dich_vu")

    async def go():
        try:
            return await pipeline.run(PipelineInput(paras, clauses, our_party="A"))
        finally:
            await host.aclose()

    r = asyncio.run(go())
    assert r.meta.contract_type == "SERVICE" and r.warnings == []
    assert any(f.source == "LLM" and f.span is not None for f in r.findings)
    assert server.busy_left == 0  # 2 lần 503 BUSY đầu tiên đã được thử lại thành công
    assert all(h.get("Authorization") == "Bearer dev-token" for h in server.seen_headers)
    assert all(h.get("X-Client-Id") == "pc-test" for h in server.seen_headers)
    # embedding đã được lưu: lần chạy sau không phải embed lại tri thức
    assert storage.vectors.stale_items("fake-hash-256", [("LAW_ARTICLE", 1, "x")])


def test_wrong_token_is_reported(server):
    host = HttpHostClient(server.url, "sai-token")

    async def go():
        try:
            await host.health()
        finally:
            await host.aclose()

    with pytest.raises(HostUnauthorized):
        asyncio.run(go())
