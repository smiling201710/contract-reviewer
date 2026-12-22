"""Đưa adapter đã huấn luyện vào Ollama (chạy trong container, không cần mạng).

Ollama từ bản 0.40 bỏ ``ADAPTER`` ("LoRA adapters are no longer supported") và ``ollama create -q``
chỉ lượng tử hóa safetensors sang int4/int8/nvfp4/mxfp4/mxfp8 (không có Q4_K_M). Vì vậy:

1. ``merge_lora.py``: gộp LoRA vào trọng số gốc, từng shard (RAM ~5 GB thay vì ~18 GB).
2. ``convert_hf_to_gguf.py`` của llama.cpp (ghim commit trong Dockerfile): safetensors → GGUF bf16.
3. Viết Modelfile dùng renderer/parser và tham số giống hệt ``qwen3.5:9b`` (so sánh công bằng).

    python export_ollama.py /out/ct-qwen35-9b-v1/adapter Qwen/Qwen3.5-9B <sha>

Sau đó trên máy host (ngoài container), lượng tử hóa bằng ``llama-quantize.exe`` đi kèm Ollama
(``<thư mục Ollama>/lib/ollama``) rồi tạo mô hình::

    llama-quantize.exe ct-qwen35-9b-v1-bf16.gguf ct-qwen35-9b-v1-q4_k_m.gguf Q4_K_M
    ollama create ct-qwen35-9b-v1 -f Modelfile
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

LLAMA_CPP = Path("/opt/llama.cpp")
# Lấy từ `ollama show qwen3.5:9b --modelfile` (Ollama 0.40.25): mô hình fine-tune phải dùng cùng
# cách dựng hội thoại (renderer/parser qwen3.5) và cùng tham số lấy mẫu với mô hình nền.
MODELFILE_TAIL = """RENDERER qwen3.5
PARSER qwen3.5
PARAMETER top_p 0.95
PARAMETER presence_penalty 1.5
PARAMETER temperature 1
PARAMETER top_k 20
"""


def main() -> int:
    if len(sys.argv) != 4 or len(sys.argv[3]) != 40:
        print(__doc__)
        return 2
    adapter, base, revision = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    run_dir = adapter.parent
    name = run_dir.name
    merged = run_dir / "merged"
    subprocess.run(
        [sys.executable, "merge_lora.py", str(adapter), base, revision, str(merged)], check=True
    )
    bf16 = run_dir / f"{name}-bf16.gguf"
    subprocess.run(
        [
            sys.executable,
            str(LLAMA_CPP / "convert_hf_to_gguf.py"),
            str(merged),
            "--outtype",
            "bf16",
            "--outfile",
            str(bf16),
        ],
        check=True,
    )
    source = json.loads((adapter / "training_source.json").read_text(encoding="utf-8"))
    (run_dir / "Modelfile").write_text(
        f"# LoRA gộp vào {base}@{revision[:12]}, eval_loss tốt nhất "
        f"{source.get('best_eval_loss')}\n"
        f"# llama-quantize.exe {bf16.name} {name}-q4_k_m.gguf Q4_K_M\n"
        f"# ollama create {name} -f Modelfile\n"
        f"FROM ./{name}-q4_k_m.gguf\n" + MODELFILE_TAIL,
        encoding="utf-8",
    )
    print(f"Đã ghi {bf16} và {run_dir / 'Modelfile'}; tiếp theo: llama-quantize → ollama create")
    return 0


if __name__ == "__main__":
    sys.exit(main())
