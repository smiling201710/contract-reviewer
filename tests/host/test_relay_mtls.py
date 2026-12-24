"""Relay ở cổng vào (cr_host.relay) và mTLS với chứng chỉ thật.

Chứng chỉ sinh bằng ``openssl`` trong thư mục tạm, theo đúng tham số của make_certs.sh; gateway
chạy bằng uvicorn thật có TLS. Không có ``openssl`` thì bỏ qua phần mTLS.
"""

import asyncio
import shutil
import socket
import ssl
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from cr_client.ai_agent.host_client import HostUnavailable, HttpHostClient
from cr_host.app import create_app
from cr_host.auth import hash_token
from cr_host.config import Settings
from cr_host.ollama import Ollama
from cr_host.relay import Relay, split_addr

from tests.host.test_gateway import FakeOllama


# ---------------------------------------------------------------------------------- relay
def test_split_addr():
    assert split_addr("gateway:8443") == ("gateway", 8443)
    assert split_addr("[::1]:9") == ("::1", 9)
    for bad in ("gateway", ":80", "gw:0", "gw:abc", "gw:70000"):
        with pytest.raises(ValueError):
            split_addr(bad)


async def _echo_server():
    async def echo(r, w):
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
        w.close()

    return await asyncio.start_server(echo, "127.0.0.1", 0)


def test_relay_forwards_both_ways_and_limits_connections():
    async def go():
        upstream = await _echo_server()
        up_port = upstream.sockets[0].getsockname()[1]
        relay = Relay(("127.0.0.1", up_port), max_conn=1, idle=5)
        server = await relay.serve(("127.0.0.1", 0))
        port = server.sockets[0].getsockname()[1]

        r, w = await asyncio.open_connection("127.0.0.1", port)
        payload = b"ma-hoa" * 50_000  # lớn hơn một lần đọc
        w.write(payload)
        w.write_eof()
        got = await asyncio.wait_for(r.read(), timeout=5)
        assert got == payload

        _r1, w1 = await asyncio.open_connection("127.0.0.1", port)
        await asyncio.sleep(0.1)
        r2, w2 = await asyncio.open_connection("127.0.0.1", port)  # vượt max_conn=1
        assert await asyncio.wait_for(r2.read(), timeout=5) == b""
        assert relay.refused == 1
        for x in (w, w1, w2):
            x.close()
        server.close()
        upstream.close()

    asyncio.run(go())


def test_relay_closes_when_upstream_is_down():
    async def go():
        with socket.socket() as s:  # cổng chắc chắn không có ai nghe
            s.bind(("127.0.0.1", 0))
            dead = s.getsockname()[1]
        relay = Relay(("127.0.0.1", dead), idle=5)
        server = await relay.serve(("127.0.0.1", 0))
        port = server.sockets[0].getsockname()[1]
        r, w = await asyncio.open_connection("127.0.0.1", port)
        assert await asyncio.wait_for(r.read(), timeout=10) == b""
        assert relay.active == 0
        w.close()
        server.close()

    asyncio.run(go())


# ---------------------------------------------------------------------------------- mTLS
def _openssl(*args, cwd):
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


def _sign(cwd: Path, name: str, subj: str, ext: str):
    _openssl(
        "req", "-newkey", "rsa:2048", "-sha256", "-nodes", "-keyout", f"{name}.key",
        "-out", f"{name}.csr", "-subj", subj, cwd=cwd,
    )  # fmt: skip
    (cwd / f"{name}.ext").write_text(ext, encoding="ascii")
    _openssl(
        "x509", "-req", "-in", f"{name}.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
        "-CAcreateserial", "-days", "2", "-sha256", "-extfile", f"{name}.ext",
        "-out", f"{name}.crt", cwd=cwd,
    )  # fmt: skip


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("không có openssl")
    d = tmp_path_factory.mktemp("pki")
    _openssl(
        "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-days", "2", "-nodes",
        "-keyout", "ca.key", "-out", "ca.crt", "-subj", "/CN=Test CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=d,
    )  # fmt: skip
    _sign(
        d, "server", "/CN=gw",
        "subjectAltName=IP:127.0.0.1\nbasicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n",
    )  # fmt: skip
    _sign(
        d, "pc1", "/CN=pc1",
        "basicConstraints=CA:FALSE\nkeyUsage=critical,digitalSignature\n"
        "extendedKeyUsage=clientAuth\n",
    )  # fmt: skip
    # chứng chỉ máy khách do CA lạ ký: phải bị từ chối
    other = d / "other"
    other.mkdir()
    _openssl(
        "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-days", "2", "-nodes",
        "-keyout", "ca.key", "-out", "ca.crt", "-subj", "/CN=Other CA", cwd=other,
    )  # fmt: skip
    _sign(other, "pc1", "/CN=pc1", "extendedKeyUsage=clientAuth\n")
    return d


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def mtls_gateway(pki, tmp_path_factory):
    tokens = tmp_path_factory.mktemp("tok") / "tokens.txt"
    tokens.write_text(f"pc1:{hash_token('tk')}:2099-12-31\n", encoding="utf-8")
    ollama = Ollama("http://ollama", transport=httpx.MockTransport(FakeOllama().handler))
    app = create_app(Settings(tokens_file=tokens), ollama)
    port = _free_port()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        ssl_certfile=str(pki / "server.crt"),
        ssl_keyfile=str(pki / "server.key"),
        ssl_ca_certs=str(pki / "ca.crt"),
        ssl_cert_reqs=ssl.CERT_REQUIRED,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    yield port
    server.should_exit = True
    thread.join(timeout=10)


def _health(port, pki, cert_dir=None):
    async def go():
        kw = {}
        if cert_dir is not None:
            kw = {
                "client_cert": str(cert_dir / "pc1.crt"),
                "client_key": str(cert_dir / "pc1.key"),
            }
        c = HttpHostClient(
            f"https://127.0.0.1:{port}",
            "tk",
            client_id="pc1",
            ca_cert=str(pki / "ca.crt"),
            retries=1,
            **kw,
        )
        try:
            h = await c.health()
            return h, c.token_expires_on
        finally:
            await c.aclose()

    return asyncio.run(go())


def test_mtls_accepts_ca_signed_client_cert(mtls_gateway, pki):
    h, expires = _health(mtls_gateway, pki, cert_dir=pki)
    assert h.api_version == "1" and expires.year == 2099


def test_mtls_rejects_missing_or_foreign_cert(mtls_gateway, pki):
    # có token đúng nhưng không có chứng chỉ máy khách
    with pytest.raises(HostUnavailable, match="cần chứng chỉ máy khách"):
        _health(mtls_gateway, pki)
    with pytest.raises(HostUnavailable, match="không do CA nội bộ cấp"):  # CA khác ký
        _health(mtls_gateway, pki, cert_dir=pki / "other")


@pytest.mark.parametrize("error", [httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError])
def test_dropped_connection_mentions_client_cert(error):
    """Cùng một lần từ chối, client có thể thấy bị đóng hoặc bị reset: đều phải nhắc chứng chỉ."""
    client = HttpHostClient("https://127.0.0.1:1", "tk")
    assert "cần chứng chỉ máy khách" in client._why_unreachable(error("ngắt"))
    refused = client._why_unreachable(httpx.ConnectError("từ chối"))
    assert "Kiểm tra Docker" in refused and "chứng chỉ" not in refused


def test_mtls_works_through_relay(mtls_gateway, pki):
    """Relay chỉ chuyển byte: TLS và mTLS vẫn kết thúc ở gateway."""
    ready = threading.Event()
    box: dict = {}

    def run_relay():
        async def main():
            relay = Relay(("127.0.0.1", mtls_gateway), idle=10)
            server = await relay.serve(("127.0.0.1", 0))
            box["port"] = server.sockets[0].getsockname()[1]
            box["stop"] = asyncio.Event()
            box["loop"] = asyncio.get_running_loop()
            ready.set()
            await box["stop"].wait()
            server.close()

        asyncio.run(main())

    t = threading.Thread(target=run_relay, daemon=True)
    t.start()
    assert ready.wait(10)
    try:
        h, _ = _health(box["port"], pki, cert_dir=pki)
        assert h.gpu_ok
        with pytest.raises(HostUnavailable):
            _health(box["port"], pki)
    finally:
        box["loop"].call_soon_threadsafe(box["stop"].set)
        t.join(timeout=10)


def test_client_cert_needs_key(pki):
    with pytest.raises(ValueError, match="khóa"):
        HttpHostClient("https://127.0.0.1:1", "tk", client_cert=str(pki / "pc1.crt"))
    with pytest.raises(ValueError, match="PEM"):
        HttpHostClient(
            "https://127.0.0.1:1",
            "tk",
            client_cert=str(pki / "ca.srl"),
            client_key=str(pki / "pc1.key"),
        )
