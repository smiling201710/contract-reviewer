"""HttpHostClient với transport giả của httpx: kiểm hành vi mà không cần mạng."""

import asyncio
import json

import httpx
import pytest
from cr_client.ai_agent.host_client import (
    HostBadOutput,
    HostBusy,
    HostUnauthorized,
    HostUnavailable,
    HostVersionMismatch,
    HttpHostClient,
    check_url,
)
from cr_shared.schemas import InferRequest


def client(handler, **kw):
    return HttpHostClient(
        "http://127.0.0.1:9", "tok", transport=httpx.MockTransport(handler), backoff=0.01, **kw
    )


def health_json(**over):
    return {
        "api_version": "1",
        "model": "m",
        "embed_model": "e",
        "gpu_ok": True,
        "queue_size": 0,
        **over,
    }


def call(c, coro_name, *args):
    async def go():
        try:
            return await getattr(c, coro_name)(*args)
        finally:
            await c.aclose()

    return asyncio.run(go())


def test_url_policy():
    assert check_url("https://gpu.noi-bo:8443/") == "https://gpu.noi-bo:8443"
    assert check_url("http://127.0.0.1:8765") == "http://127.0.0.1:8765"
    with pytest.raises(ValueError, match="HTTPS"):
        check_url("http://192.168.1.20:8000")
    with pytest.raises(ValueError, match="không hợp lệ"):
        check_url("ftp://x")


def test_headers_and_health():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(req.headers)
        return httpx.Response(200, json=health_json())

    h = call(client(handler, client_id="pc-07"), "health")
    assert h.embed_model == "e"
    assert seen["authorization"] == "Bearer tok" and seen["x-client-id"] == "pc-07"
    assert seen["x-api-version"] == "1"


def test_version_mismatch():
    with pytest.raises(HostVersionMismatch):
        call(client(lambda r: httpx.Response(200, json=health_json(api_version="2"))), "health")


@pytest.mark.parametrize(
    ("status", "body", "exc"),
    [
        (401, {"code": "UNAUTHORIZED", "message": "sai token"}, HostUnauthorized),
        (409, {"code": "API_VERSION_MISMATCH", "message": "v2"}, HostVersionMismatch),
        (422, {"code": "BAD_MODEL_OUTPUT", "message": "json"}, HostBadOutput),
        (403, "<html>forbidden</html>", HostUnauthorized),
    ],
)
def test_error_mapping_without_retry(status, body, exc):
    calls = []

    def handler(req):
        calls.append(1)
        return (
            httpx.Response(status, json=body)
            if isinstance(body, dict)
            else httpx.Response(status, text=body)
        )

    with pytest.raises(exc):
        call(client(handler), "health")
    assert len(calls) == 1  # lỗi cấu hình: không thử lại


def test_busy_is_retried_then_succeeds():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={"code": "BUSY", "message": "GPU bận"})
        return httpx.Response(200, json=health_json())

    assert call(client(handler, retries=3), "health").gpu_ok
    assert len(calls) == 3


def test_busy_gives_up_after_retries_and_connect_errors_map():
    with pytest.raises(HostBusy):
        call(
            client(lambda r: httpx.Response(503, json={"code": "BUSY", "message": "x"}), retries=2),
            "health",
        )

    def refuse(req):
        raise httpx.ConnectError("refused")

    with pytest.raises(HostUnavailable):
        call(client(refuse, retries=2), "health")


def test_infer_checks_request_id_and_schema():
    req = InferRequest(task="CLASSIFY")

    def ok(r):
        body = json.loads(r.content)
        return httpx.Response(
            200,
            json={
                "request_id": body["request_id"],
                "task": "CLASSIFY",
                "model": "m",
                "prompt_version": "p1",
                "result": {"contract_type": "SALE", "is_commercial": True},
                "usage": {"prompt_tokens": 1, "output_tokens": 1, "latency_ms": 1},
            },
        )

    assert call(client(ok), "infer", req).classify_output().contract_type == "SALE"

    def wrong_id(r):
        resp = ok(r)
        data = resp.json() | {"request_id": "00000000-0000-0000-0000-000000000000"}
        return httpx.Response(200, json=data)

    with pytest.raises(HostBadOutput, match="không khớp"):
        call(client(wrong_id), "infer", req)
    with pytest.raises(HostBadOutput, match="lược đồ"):
        call(client(lambda r: httpx.Response(200, json={"x": 1})), "infer", req)
    with pytest.raises(HostBadOutput, match="JSON"):
        call(client(lambda r: httpx.Response(200, text="not json")), "infer", req)


def test_embed_is_batched_by_64():
    sizes = []

    def handler(r):
        texts = json.loads(r.content)["texts"]
        sizes.append(len(texts))
        return httpx.Response(200, json={"model": "e", "vectors": [[1.0, 0.0]] * len(texts)})

    resp = call(client(handler), "embed", [f"t{i}" for i in range(150)])
    assert sizes == [64, 64, 22] and len(resp.vectors) == 150

    with pytest.raises(HostBadOutput, match="Số vector"):
        call(
            client(lambda r: httpx.Response(200, json={"model": "e", "vectors": []})),
            "embed",
            ["a"],
        )
