"""Xuất GGUF bf16 với LoRA gộp ngay khi đọc từng tensor: không ghi thư mục ``merged`` (~18 GB).

Kết quả giống ``export_ollama.py`` (merge_lora.py rồi convert_hf_to_gguf.py): cùng công thức
W + scale · B @ A tính ở float32 rồi ép về kiểu gốc, cùng cách ánh xạ tên. Khác ở chỗ trọng số gốc
được đọc thẳng từ cache Hugging Face, nên trên đĩa chỉ có thêm tệp bf16.

    python export_stream.py /out/ct-qwen35-9b-v2/adapter Qwen/Qwen3.5-9B <sha>
    python export_stream.py ... --check /out/ct-qwen35-9b-v1/ct-qwen35-9b-v1-q4_k_m.gguf

``--check``: không ghi gì. So một số tensor với công thức của merge_lora.py (đọc bằng thư viện
safetensors, độc lập với llama.cpp) và so tên, kích thước tensor, khóa metadata với GGUF đã có.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

LLAMA_CPP = Path("/opt/llama.cpp")


def load_pairs(adapter: Path, weight_map: dict[str, str]):
    """Đọc adapter -> ({tên trọng số gốc: {"A", "B"}}, scale); kiểm như merge_lora.py."""
    from merge_lora import base_key
    from safetensors import safe_open

    cfg = json.loads((adapter / "adapter_config.json").read_text(encoding="utf-8"))
    if cfg.get("use_dora") or cfg.get("use_rslora") or cfg.get("fan_in_fan_out"):
        raise SystemExit("chỉ hỗ trợ LoRA thường (không DoRA/rsLoRA/fan_in_fan_out)")
    prefix = (
        "model.language_model.layers."
        if any(k.startswith("model.language_model.layers.") for k in weight_map)
        else "model.layers."
    )
    pairs: dict[str, dict] = {}
    with safe_open(str(adapter / "adapter_model.safetensors"), "pt") as f:
        for k in f.keys():  # noqa: SIM118 (safe_open không lặp trực tiếp được)
            name, ab = base_key(k, prefix)
            pairs.setdefault(name, {})[ab] = f.get_tensor(k)
    bad = [n for n in pairs if n not in weight_map or set(pairs[n]) != {"A", "B"}]
    if bad or not pairs:
        raise SystemExit(f"{len(bad)} lớp adapter không khớp mô hình gốc, vd {bad[:3]}")
    return pairs, cfg["lora_alpha"] / cfg["r"]


def merged(w, pair: dict, scale: float):
    return (w.float() + scale * (pair["B"].float() @ pair["A"].float())).to(w.dtype)


def install_hook(pairs: dict, scale: float) -> Counter:
    """Cho llama.cpp nhận tensor đã gộp LoRA khi nó đọc safetensors; trả bộ đếm số lần gộp."""
    import gguf
    from conversion.base import LazyTorchTensor

    names: dict[tuple[str, int], str] = {}  # (tệp, vị trí) -> tên tensor
    used: Counter = Counter()

    def key(t) -> tuple[str, int]:
        return str(t.data_range.filename), t.data_range.offset

    local_init = gguf.utility.SafetensorsLocal.__init__

    def init(self, *args, **kwargs):
        local_init(self, *args, **kwargs)
        names.update({key(t): n for n, t in self.tensors.items()})

    original = LazyTorchTensor.from_local_tensor.__func__

    def from_local_tensor(cls, t):
        base = original(cls, t)
        name = names[key(t)]
        if name not in pairs:
            return base

        def load(lazy):
            used[name] += 1
            return merged(cls.to_eager(lazy), pairs[name], scale)

        return cls(meta=cls.meta_with_dtype_and_shape(base.dtype, base.shape), args=(t,),
                   func=lambda _t: load(base))  # fmt: skip

    gguf.utility.SafetensorsLocal.__init__ = init
    LazyTorchTensor.from_local_tensor = classmethod(from_local_tensor)
    return used


def grouped_rows(func, arr, otype, oshape):
    """Thay ``gguf.quants._apply_over_grouped_rows``: cùng kết quả, ít RAM hơn.

    Bản gốc giữ mọi mảnh trong một list rồi nối lại, tức cần thêm một bản sao đầu ra. Với bảng từ
    vựng (248k × 4096) đỉnh là ~7,6 GB và container bị dừng vì hết bộ nhớ; ghi thẳng: ~5,7 GB.
    """
    import numpy as np

    rows = arr.reshape((-1, arr.shape[-1]))
    out = np.empty(shape=int(np.prod(oshape)), dtype=otype)
    pos = 0
    for group in np.array_split(rows, (rows.shape[0] // 16) or 1):
        part = func(group).ravel()
        out[pos : pos + part.size] = part
        pos += part.size
    if pos != out.size:
        raise ValueError(f"thiếu dữ liệu khi chuyển kiểu: {pos}/{out.size}")
    return out.reshape(oshape)


def build(snap: Path, outfile: Path, name: str, dry_run: bool):
    import gguf
    from conversion import ModelType, get_model_class
    from conversion.base import ModelBase, get_model_architecture

    arch = get_model_architecture(ModelBase.load_hparams(snap, False), ModelType.TEXT)
    cls = get_model_class(arch, mmproj=False)
    return cls(snap, gguf.LlamaFileType.MOSTLY_BF16, outfile, model_name=name, dry_run=dry_run)


def dims(shape) -> tuple[int, ...]:
    """Bỏ các chiều 1 ở cuối: llama-quantize ghi đủ 4 chiều, bộ chuyển đổi thì không."""
    d = [int(x) for x in shape]
    while len(d) > 1 and d[-1] == 1:
        d.pop()
    return tuple(d)


def check(model, snap: Path, weight_map: dict, pairs: dict, scale: float, ref: Path) -> int:
    import torch
    from conversion.base import LazyTorchTensor
    from gguf import GGUFReader, utility
    from safetensors import safe_open

    # 1) giá trị: đủ mọi loại lớp, rải đều theo chiều sâu mô hình
    by_kind: dict[str, list[str]] = {}
    for n in sorted(pairs):
        by_kind.setdefault(n.split(".layers.")[1].split(".", 1)[1], []).append(n)
    sample = sorted({v[i] for v in by_kind.values() for i in (0, len(v) // 2, -1)})
    changed = 0
    for n in sample:
        with utility.SafetensorsLocal(snap / weight_map[n]) as part:
            got = LazyTorchTensor.to_eager(LazyTorchTensor.from_local_tensor(part[n]))
        with safe_open(str(snap / weight_map[n]), "pt") as f:
            w = f.get_tensor(n)
        a, b = pairs[n]["A"].float(), pairs[n]["B"].float()
        want = (w.float() + scale * (b @ a)).to(w.dtype)
        if got.dtype != want.dtype or not torch.equal(got, want):
            raise SystemExit(f"SAI: {n} khác merge_lora.py")
        changed += not torch.equal(want, w)
    print(f"giá trị: {len(sample)} tensor / {len(by_kind)} loại lớp khớp từng bit; "
          f"{changed} khác trọng số gốc")  # fmt: skip

    # 2) cấu trúc: so với GGUF tham chiếu
    model.prepare_tensors()
    model.prepare_metadata(vocab_only=False)
    mine = {n: dims(reversed(t.shape))
            for part in model.gguf_writer.tensors for n, t in part.items()}  # fmt: skip
    r = GGUFReader(str(ref))
    theirs = {t.name: dims(t.shape) for t in r.tensors}
    diff = [(n, mine.get(n), theirs.get(n)) for n in sorted(mine.keys() | theirs.keys())
            if mine.get(n) != theirs.get(n)]  # fmt: skip
    print(f"lệch {len(diff)}:", diff[:6])
    keys = {k for part in model.gguf_writer.kv_data for k in part}
    ref_keys = {k for k in r.fields if not k.startswith("GGUF.")}
    print(f"tensor: {len(mine)} so với {len(theirs)}; tên và kích thước giống: {mine == theirs}")
    print("khóa metadata chỉ có ở bản mới:", sorted(keys - ref_keys))
    print("khóa metadata chỉ có ở tham chiếu:", sorted(ref_keys - keys))
    size = sum(t.nbytes for part in model.gguf_writer.tensors for t in part.values())
    print(f"dữ liệu tensor bf16: {size / 2**30:.2f} GiB")
    print(f"cặp LoRA: {len(pairs)}; scale {scale}")
    return 0 if mine == theirs else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("adapter", type=Path)
    ap.add_argument("base")
    ap.add_argument("revision")
    ap.add_argument("--check", type=Path, metavar="GGUF", help="chỉ kiểm, không ghi tệp")
    args = ap.parse_args()
    if len(args.revision) != 40:
        ap.error("revision phải là SHA commit đủ 40 ký tự")
    sys.path[:0] = [str(LLAMA_CPP), str(LLAMA_CPP / "gguf-py")]

    import torch
    from download_base import ALLOW
    from export_ollama import MODELFILE_TAIL
    from huggingface_hub import snapshot_download

    snap = Path(
        snapshot_download(
            args.base, revision=args.revision, allow_patterns=ALLOW, local_files_only=True
        )
    )
    weight_map = json.loads((snap / "model.safetensors.index.json").read_text())["weight_map"]
    pairs, scale = load_pairs(args.adapter, weight_map)
    used = install_hook(pairs, scale)
    import gguf.quants

    gguf.quants._apply_over_grouped_rows = grouped_rows
    run_dir = args.adapter.parent
    name = run_dir.name
    bf16 = run_dir / f"{name}-bf16.gguf"
    if not args.check and bf16.exists():
        raise SystemExit(f"đã có {bf16}, không ghi đè")

    with torch.inference_mode():
        model = build(snap, bf16, name, dry_run=bool(args.check))
        if args.check:
            return check(model, snap, weight_map, pairs, scale, args.check)
        model.write()
    if set(used) != set(pairs) or set(used.values()) != {1}:
        raise SystemExit(
            f"chỉ gộp {len(used)}/{len(pairs)} lớp, số lần {Counter(used.values())}: BỎ tệp {bf16}"
        )

    source = json.loads((args.adapter / "training_source.json").read_text(encoding="utf-8"))
    (run_dir / "Modelfile").write_text(
        f"# LoRA gộp vào {args.base}@{args.revision[:12]} (export_stream.py), "
        f"bước {source.get('exported_step', source.get('final_step'))}, "
        f"eval_loss {source.get('exported_eval_loss', source.get('best_eval_loss'))}\n"
        f"# llama-quantize.exe {bf16.name} {name}-q4_k_m.gguf Q4_K_M\n"
        f"# ollama create {name} -f Modelfile\n"
        f"FROM ./{name}-q4_k_m.gguf\n" + MODELFILE_TAIL,
        encoding="utf-8",
    )
    print(f"Đã gộp {len(used)} lớp (scale {scale}), ghi {bf16}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
