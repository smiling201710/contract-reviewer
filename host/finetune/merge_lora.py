"""Gộp LoRA adapter vào trọng số gốc, từng shard một (không cần nạp cả mô hình vào RAM).

Ollama từ bản 0.40 bỏ ``ADAPTER`` ("LoRA adapters are no longer supported"), nên mô hình
fine-tune phải được gộp sẵn rồi ``ollama create -q q4_K_M`` từ thư mục safetensors. Gộp cả mô
hình bf16 trong RAM cần ~18 GB; ở đây đọc từng shard (~4,5 GB), cộng W += scale · B @ A cho đúng
các lớp có adapter, ghi shard mới cùng tên. Mọi cặp lora_A/lora_B phải được dùng đúng một lần.

    python merge_lora.py /out/ct-qwen35-9b-v1/adapter Qwen/Qwen3.5-9B <sha> \\
        /out/ct-qwen35-9b-v1/merged
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

PEFT_PREFIX = "base_model.model.model.layers."


def base_key(adapter_key: str, layer_prefix: str) -> tuple[str, str]:
    """``base_model.model.model.layers.3.mlp.up_proj.lora_A.weight`` -> (tên trọng số gốc, A|B)."""
    if not adapter_key.startswith(PEFT_PREFIX):
        raise ValueError(f"tên lạ trong adapter: {adapter_key}")
    rest = adapter_key[len(PEFT_PREFIX) :]
    module, kind, _ = rest.rsplit(".", 2)  # "3.mlp.up_proj", "lora_A", "weight"
    return f"{layer_prefix}{module}.weight", kind[-1]


def main() -> int:
    if len(sys.argv) != 5 or len(sys.argv[3]) != 40:
        print(__doc__)
        return 2
    adapter, base, revision, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3], Path(sys.argv[4])

    import torch
    from download_base import ALLOW
    from huggingface_hub import snapshot_download
    from safetensors import safe_open
    from safetensors.torch import save_file

    cfg = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
    if cfg.get("use_dora") or cfg.get("use_rslora") or cfg.get("fan_in_fan_out"):
        raise SystemExit("chỉ hỗ trợ LoRA thường (không DoRA/rsLoRA/fan_in_fan_out)")
    scale = cfg["lora_alpha"] / cfg["r"]

    snap = Path(
        snapshot_download(base, revision=revision, allow_patterns=ALLOW, local_files_only=True)
    )
    weight_map = json.loads((snap / "model.safetensors.index.json").read_text())["weight_map"]
    # Mô hình đa phương thức: lớp chữ nằm dưới model.language_model.layers.
    layer_prefix = (
        "model.language_model.layers."
        if any(k.startswith("model.language_model.layers.") for k in weight_map)
        else "model.layers."
    )

    pairs: dict[str, dict[str, torch.Tensor]] = {}
    with safe_open(str(adapter / "adapter_model.safetensors"), "pt") as f:
        for k in f.keys():  # noqa: SIM118 (safe_open không lặp trực tiếp được)
            name, ab = base_key(k, layer_prefix)
            pairs.setdefault(name, {})[ab] = f.get_tensor(k)
    missing = [n for n in pairs if n not in weight_map or set(pairs[n]) != {"A", "B"}]
    if missing:
        raise SystemExit(f"{len(missing)} lớp adapter không khớp mô hình gốc, vd {missing[:3]}")

    out.mkdir(parents=True, exist_ok=True)
    used = 0
    for shard in sorted(set(weight_map.values())):
        tensors = {}
        with safe_open(str(snap / shard), "pt") as f:
            meta = f.metadata()
            for k in f.keys():  # noqa: SIM118 (safe_open không lặp trực tiếp được)
                w = f.get_tensor(k)
                if k in pairs:
                    a, b = pairs[k]["A"].float(), pairs[k]["B"].float()
                    w = (w.float() + scale * (b @ a)).to(w.dtype)
                    used += 1
                tensors[k] = w
        save_file(tensors, str(out / shard), metadata=meta)
        print(f"{shard}: {len(tensors)} tensor", flush=True)
        del tensors
    if used != len(pairs):
        raise SystemExit(f"chỉ gộp {used}/{len(pairs)} lớp")

    for p in snap.iterdir():  # cấu hình, tokenizer, index (đã giải symlink của cache)
        if not p.name.endswith(".safetensors"):
            shutil.copyfile(p.resolve(), out / p.name)
    (out / "merge_source.json").write_text(
        json.dumps(
            {
                "base": base,
                "revision": revision,
                "adapter": str(adapter),
                "scale": scale,
                "merged_layers": used,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"Đã gộp {used} lớp (scale {scale}) vào {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
