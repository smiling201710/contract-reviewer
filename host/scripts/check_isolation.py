"""Kiểm tra cách ly của máy chủ suy luận đang chạy (4 lớp trong thiết kế bảo mật).

    uv run python host/scripts/check_isolation.py [--project contract-reviewer-host]

Đọc cấu hình thật bằng ``docker inspect`` (không đọc compose.yaml, vì thứ đang chạy mới là thứ
cần kiểm):

1. ollama: mọi mạng đều ``internal`` (không có đường ra), không công bố cổng, mô hình gắn chỉ đọc.
2. Cổng vào: chỉ edge công bố cổng; báo địa chỉ đang nghe (0.0.0.0 = mọi card mạng).
3. gateway (nơi thấy nội dung điều khoản): mọi mạng đều internal, read_only, bỏ hết capability.
4. Máy chủ có ra được Internet không (chỉ báo: khi xử lý hợp đồng thật nên ngắt).
Thêm: token không có hạn trong tokens.txt.

Mã thoát 0 khi lớp 1–3 đạt, 1 nếu có lớp không đạt. Không in token, khóa hay nội dung tệp bí mật.
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "host" / "src"))

from cr_host.auth import read_entries  # noqa: E402


def docker(*args: str) -> str:
    out = subprocess.run(["docker", *args], capture_output=True, text=True, encoding="utf-8")
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f"docker {args[0]} lỗi")
    return out.stdout


def inspect(kind: str, names: list[str]) -> list[dict]:
    return json.loads(docker(kind, "inspect", *names)) if names else []


def containers(project: str) -> dict[str, dict]:
    ids = docker("ps", "-q", "--filter", f"label=com.docker.compose.project={project}").split()
    found = inspect("container", ids)
    return {c["Config"]["Labels"]["com.docker.compose.service"]: c for c in found}


def networks_of(c: dict) -> dict[str, bool]:
    names = list(c["NetworkSettings"]["Networks"])
    return {n["Name"]: bool(n.get("Internal")) for n in inspect("network", names)}


def published(c: dict) -> list[str]:
    ports = c["NetworkSettings"].get("Ports") or {}
    return [f"{b['HostIp'] or '0.0.0.0'}:{b['HostPort']}" for v in ports.values() if v for b in v]


def host_has_internet() -> bool:
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=3).close()
        return True
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", default="contract-reviewer-host")
    ap.add_argument("--tokens", type=Path, default=ROOT / "host/docker/secrets/tokens.txt")
    args = ap.parse_args(argv)

    cs = containers(args.project)
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        results.append((name, ok, detail))

    ol = cs.get("ollama")
    if ol is None:
        check("1. Container mô hình", False, "không thấy container ollama đang chạy")
    else:
        nets = networks_of(ol)
        ro = all(not m.get("RW", True) for m in ol["Mounts"] if m["Destination"] == "/models")
        ok = all(nets.values()) and not published(ol) and ro
        check(
            "1. Container mô hình",
            ok,
            f"mạng {nets}, cổng công bố {published(ol) or 'không'}, /models chỉ đọc: {ro}",
        )

    exposed = {s: published(c) for s, c in cs.items() if published(c)}
    front = exposed.get("edge") or exposed.get("gateway") or []
    only_edge = set(exposed) <= {"edge"}
    wide = any(p.startswith(("0.0.0.0", "[::]", "::")) for p in front)
    check(
        "2. Cổng vào duy nhất",
        bool(front) and only_edge,
        f"cổng công bố {exposed or 'không'}"
        + (" — đang nghe trên mọi card mạng, nên gắn IP LAN cụ thể" if wide else ""),
    )

    gw = cs.get("gateway")
    if gw is None:
        check("3. Gateway không có đường ra", False, "không thấy container gateway")
    else:
        nets = networks_of(gw)
        hc = gw["HostConfig"]
        hardened = hc.get("ReadonlyRootfs") and "ALL" in (hc.get("CapDrop") or [])
        check(
            "3. Gateway không có đường ra",
            all(nets.values()) and not published(gw) and bool(hardened),
            f"mạng {nets}, read_only+cap_drop ALL: {bool(hardened)}"
            + ("" if all(nets.values()) else " — gateway còn ở mạng có đường ra Internet"),
        )

    online = host_has_internet()
    results.append(
        (
            "4. Máy chủ không có Internet",
            not online,
            "máy chủ đang ra được Internet (chấp nhận khi phát triển; khi xử lý hợp đồng thật "
            "nên chỉ nối LAN)"
            if online
            else "máy chủ không ra được Internet",
        )
    )

    print(f"Dự án Docker: {args.project}")
    for name, ok, detail in results:
        mark = "ĐẠT " if ok else ("LƯU Ý" if name.startswith("4.") else "KHÔNG")
        print(f"[{mark}] {name}: {detail}")
    if args.tokens.exists():
        forever = sorted({e.client for e in read_entries(args.tokens) if e.expires_on is None})
        if forever:
            print(
                f"[LƯU Ý] Token không có hạn: {', '.join(forever)} — "
                "dùng `python -m cr_host.tokens rotate <client>` để chuyển sang token có hạn"
            )
    return 0 if all(ok for name, ok, _ in results if not name.startswith("4.")) else 1


if __name__ == "__main__":
    raise SystemExit(main())
