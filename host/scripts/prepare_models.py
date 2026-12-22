"""Chuẩn bị mô hình offline cho máy chủ suy luận (bước DUY NHẤT cần Internet).

Tải mô hình từ thư viện chính thức của Ollama (registry.ollama.ai) vào thư mục có đúng cấu trúc
kho mô hình của Ollama, để container model-server dùng ngay mà không cần ``ollama pull``:

    <dest>/manifests/registry.ollama.ai/library/<tên>/<tag>
    <dest>/blobs/sha256-<hex>

Registry lưu theo mã băm nội dung: mỗi tệp được kiểm sha256 khớp với digest trong manifest trước
khi nhận, nên tệp hỏng hoặc bị tráo đều bị loại. Tải dở thì chạy lại để tải tiếp (HTTP Range).

    uv run python host/scripts/prepare_models.py                 # các mô hình mặc định
    uv run python host/scripts/prepare_models.py qwen3.5:9b      # một mô hình
    uv run python host/scripts/prepare_models.py --list          # xem dung lượng, không tải
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

REGISTRY = "https://registry.ollama.ai"
MANIFEST_TYPE = "application/vnd.docker.distribution.manifest.v2+json"

# Ứng viên cho spike S3 (chọn 1 mô hình gốc + 1 mô hình embedding). Đều Apache-2.0/MIT.
DEFAULT_MODELS = [
    "qwen3.5:9b",  # Qwen/Qwen3.5-9B — 201 ngôn ngữ, gọi công cụ
    "gemma4:12b",  # google/gemma-4-12B-it — >140 ngôn ngữ, agentic
    "ministral-3:8b",  # mistralai/Ministral-3-8B-Instruct-2512 — function calling
    "bge-m3:latest",  # BAAI/bge-m3 — embedding đa ngôn ngữ (MIT)
    "qwen3-embedding:0.6b",  # Qwen/Qwen3-Embedding-0.6B — embedding đa ngôn ngữ
]
DEST = Path(__file__).resolve().parents[1] / "models" / "ollama"
CHUNK = 1 << 20


def _open(url: str, headers: dict[str, str] | None = None):
    hdrs = {"User-Agent": "contract-reviewer-setup", **(headers or {})}
    req = urllib.request.Request(url, headers=hdrs)
    return urllib.request.urlopen(req, timeout=60)


def parse(ref: str) -> tuple[str, str]:
    name, _, tag = ref.partition(":")
    return name, tag or "latest"


def fetch_manifest(name: str, tag: str) -> tuple[bytes, dict]:
    with _open(f"{REGISTRY}/v2/library/{name}/manifests/{tag}", {"Accept": MANIFEST_TYPE}) as r:
        raw = r.read()
    return raw, json.loads(raw)


def blob_path(dest: Path, digest: str) -> Path:
    algo, _, hexd = digest.partition(":")
    if algo != "sha256" or len(hexd) != 64:
        raise ValueError(f"digest không hợp lệ: {digest}")
    return dest / "blobs" / f"sha256-{hexd}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def download_blob(name: str, layer: dict, dest: Path) -> None:
    digest, size = layer["digest"], layer["size"]
    final = blob_path(dest, digest)
    if final.exists() and final.stat().st_size == size:
        return
    final.parent.mkdir(parents=True, exist_ok=True)
    part = final.with_suffix(".partial")
    have = part.stat().st_size if part.exists() else 0
    if have > size:
        part.unlink()
        have = 0
    if have < size:
        headers = {"Range": f"bytes={have}-"} if have else {}
        with _open(f"{REGISTRY}/v2/library/{name}/blobs/{digest}", headers) as r:
            if have and r.status != 206:  # máy chủ không hỗ trợ Range: tải lại từ đầu
                have = 0
            mode = "ab" if have else "wb"
            t0, done, last = time.monotonic(), have, 0.0
            with part.open(mode) as f:
                while chunk := r.read(CHUNK):
                    f.write(chunk)
                    done += len(chunk)
                    now = time.monotonic()
                    if now - last > 15:
                        speed = (done - have) / max(now - t0, 1e-6) / 1e6
                        gb = f"{done / 1e9:6.2f}/{size / 1e9:.2f} GB"
                        print(f"    {gb}  {speed:5.1f} MB/s", flush=True)
                        last = now
    got = sha256_file(part)
    if "sha256:" + got != digest:
        part.unlink()
        raise RuntimeError(f"sai mã băm {digest[:19]}… (nhận {got[:12]}…): đã xóa, chạy lại")
    part.replace(final)


def prepare(ref: str, dest: Path, list_only: bool = False) -> int:
    name, tag = parse(ref)
    raw, manifest = fetch_manifest(name, tag)
    layers = [*manifest["layers"], manifest["config"]]
    total = sum(layer["size"] for layer in layers)
    print(f"{name}:{tag}  {total / 1e9:.2f} GB, {len(layers)} tệp", flush=True)
    if list_only:
        return total
    for layer in layers:
        kind = layer["mediaType"].rsplit(".", 1)[-1]
        print(f"  {kind:<10} {layer['size'] / 1e9:6.2f} GB  {layer['digest'][:19]}…", flush=True)
        download_blob(name, layer, dest)
    mpath = dest / "manifests" / "registry.ollama.ai" / "library" / name / tag
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_bytes(raw)  # ghi manifest SAU khi mọi blob đã kiểm xong
    print(f"  OK  -> {mpath.relative_to(dest)}", flush=True)
    return total


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("models", nargs="*", default=DEFAULT_MODELS)
    ap.add_argument("--dest", type=Path, default=DEST)
    ap.add_argument("--list", action="store_true", help="chỉ in dung lượng")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # console Windows cp1252
    failed = []
    total = 0
    for ref in args.models:
        try:
            total += prepare(ref, args.dest, args.list)
        except Exception as e:  # tiếp tục mô hình khác, báo lỗi ở cuối
            print(f"  LỖI {ref}: {e}", flush=True)
            failed.append(ref)
    print(f"Tổng: {total / 1e9:.2f} GB; lỗi: {failed or 'không'}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
