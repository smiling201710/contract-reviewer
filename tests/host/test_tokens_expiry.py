"""Token có thời hạn và xoay vòng (cr_host.auth, cr_host.tokens) + header X-Token-Expires."""

import asyncio
from datetime import date, timedelta

import httpx
import pytest
from cr_client.ai_agent.host_client import HostUnauthorized, HttpHostClient, parse_expiry
from cr_host import tokens as cli
from cr_host.app import create_app
from cr_host.auth import TokenStore, hash_token, parse_line, utc_today
from cr_host.config import Settings
from cr_host.ollama import Ollama

from tests.host.test_gateway import FakeOllama

H = "a" * 64
TODAY = date(2027, 3, 1)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (f"pc:{H}", ("pc", None)),
        (f"pc:{H}:2027-06-30", ("pc", date(2027, 6, 30))),
        (f"  pc : {H.upper()} ", ("pc", None)),  # khoảng trắng, chữ hoa trong mã băm
        ("# chú thích", None),
        ("", None),
        (f"pc:{H}:30/06/2027", None),  # ngày hỏng: bỏ dòng, không đoán
        ("pc:abc", None),
        (f"pc:{H}:2027-06-30:x", None),
        (f":{H}", None),
    ],
)
def test_parse_line(line, expected):
    e = parse_line(line)
    assert (None if e is None else (e.client, e.expires_on)) == expected


def test_store_rejects_expired_token_but_reports_why(tmp_path):
    f = tmp_path / "t.txt"
    f.write_text(
        f"old:{hash_token('t-old')}:2027-02-28\n"
        f"today:{hash_token('t-today')}:2027-03-01\n"
        f"never:{hash_token('t-never')}\n",
        encoding="utf-8",
    )
    store = TokenStore(f)
    assert store.client_for("t-old", today=TODAY) is None
    assert store.lookup("t-old").client == "old"  # vẫn tìm thấy để báo "đã hết hạn"
    assert store.client_for("t-today", today=TODAY) == "today"  # dùng được hết ngày hết hạn
    assert store.client_for("t-never", today=TODAY) == "never"
    assert store.client_for("khong-co", today=TODAY) is None


def _token(capsys) -> str:
    out = capsys.readouterr().out.strip().splitlines()
    return next(ln for ln in out if len(ln) >= 40 and " " not in ln)


def test_cli_add_rotate_prune(tmp_path, capsys):
    f = tmp_path / "t.txt"
    args = ["--file", str(f)]
    assert cli.main([*args, "add", "pc1"], today=TODAY) == 0
    t1 = _token(capsys)
    assert f.read_text().strip().endswith(":2027-08-28")  # mặc định 180 ngày
    assert cli.main([*args, "add", "pc2", "--days", "0"], today=TODAY) == 0
    capsys.readouterr()
    assert parse_line(f.read_text().splitlines()[-1]).expires_on is None

    # xoay vòng: token mới 180 ngày, token cũ chỉ còn 7 ngày
    assert cli.main([*args, "rotate", "pc1"], today=TODAY) == 0
    t2 = _token(capsys)
    store = TokenStore(f)
    assert store.client_for(t1, today=TODAY + timedelta(days=7)) == "pc1"
    assert store.client_for(t1, today=TODAY + timedelta(days=8)) is None
    assert store.client_for(t2, today=TODAY + timedelta(days=100)) == "pc1"
    assert store.clients() == ["pc2", "pc1"]

    assert cli.main([*args, "list"], today=TODAY + timedelta(days=8)) == 0
    listing = capsys.readouterr().out
    assert "ĐÃ HẾT HẠN" in listing and "không hết hạn" in listing
    assert t1 not in listing and hash_token(t1) not in listing  # không in token hay mã băm

    assert cli.main([*args, "prune"], today=TODAY + timedelta(days=8)) == 0
    assert hash_token(t1) not in f.read_text() and hash_token(t2) in f.read_text()

    # xoay vòng không thời gian chuyển tiếp: token cũ mất hiệu lực ngay
    assert cli.main([*args, "rotate", "pc1", "--grace-days", "0"], today=TODAY) == 0
    t3 = _token(capsys)
    assert hash_token(t2) not in f.read_text() and hash_token(t3) in f.read_text()

    assert cli.main([*args, "rotate", "khong-co"], today=TODAY) == 1
    assert cli.main([*args, "add", "pc3", "--days", "-1"], today=TODAY) == 2
    assert cli.main([*args, "revoke", "pc1"], today=TODAY) == 0
    assert "pc1:" not in f.read_text()


def test_rotate_never_extends_an_old_expiry(tmp_path, capsys):
    f = tmp_path / "t.txt"
    f.write_text(f"pc:{hash_token('cu')}:2027-03-03\n", encoding="utf-8")
    assert cli.main(["--file", str(f), "rotate", "pc"], today=TODAY) == 0
    assert TokenStore(f).lookup("cu").expires_on == date(2027, 3, 3)  # không kéo dài tới 08/03


def _gateway(tmp_path, line: str):
    tokens = tmp_path / "tokens.txt"
    tokens.write_text(line + "\n", encoding="utf-8")
    ollama = Ollama("http://ollama", transport=httpx.MockTransport(FakeOllama().handler))
    return create_app(Settings(tokens_file=tokens), ollama)


def _health(app, token="tk"):
    async def go():
        c = HttpHostClient(
            "http://127.0.0.1", token, client_id="pc", transport=httpx.ASGITransport(app=app)
        )
        try:
            await c.health()
            return c.token_expires_on
        finally:
            await c.aclose()

    return asyncio.run(go())


def test_gateway_reports_expiry_and_rejects_expired(tmp_path):
    soon = utc_today() + timedelta(days=10)
    app = _gateway(tmp_path, f"pc:{hash_token('tk')}:{soon.isoformat()}")
    assert _health(app) == soon
    assert _health(_gateway(tmp_path, f"pc:{hash_token('tk')}")) == date.max

    past = utc_today() - timedelta(days=1)
    with pytest.raises(HostUnauthorized, match="hết hạn ngày"):
        _health(_gateway(tmp_path, f"pc:{hash_token('tk')}:{past.isoformat()}"))


def test_parse_expiry_header():
    assert parse_expiry("2027-06-30") == date(2027, 6, 30)
    assert parse_expiry("never") == date.max
    assert parse_expiry(None) is None
    assert parse_expiry("ngày mai") is None
