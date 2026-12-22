"""Tải trọng số gốc từ Hugging Face theo SHA commit đã kiểm (bước DUY NHẤT cần mạng).

Chỉ lấy tệp cấu hình, tokenizer và safetensors (không lấy .bin/pickle, không lấy mã Python của
repo); sau đó huấn luyện chạy với mạng tắt (HF_HUB_OFFLINE=1, network_mode: none).

    python download_base.py Qwen/Qwen3.5-9B c202236235762e1c871ad0ccb60c8ee5ba337b9a
"""

from __future__ import annotations

import sys

ALLOW = ["*.json", "*.safetensors", "tokenizer*", "*.model", "*.txt", "*.jinja"]


def main() -> int:
    if len(sys.argv) != 3 or len(sys.argv[2]) != 40:
        print(__doc__)
        return 2
    from huggingface_hub import snapshot_download

    path = snapshot_download(sys.argv[1], revision=sys.argv[2], allow_patterns=ALLOW)
    print(f"Đã tải {sys.argv[1]}@{sys.argv[2][:12]} vào {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
