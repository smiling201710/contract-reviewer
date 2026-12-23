"""Fine-tune QLoRA mô hình nền trên dữ liệu SFT do tools/make_dataset.py sinh ra.

Chạy trong container ``host/finetune/Dockerfile`` (Linux + CUDA, mạng chỉ mở lúc tải trọng số).
Trọng số gốc tải từ Hugging Face theo đúng ``--revision`` (SHA commit) đã kiểm, không theo nhánh.

* 4-bit NF4 + double quant (bitsandbytes), tính toán bf16 nếu GPU hỗ trợ (RTX 3060: có).
* LoRA chỉ gắn vào các lớp tuyến tính của phần NGÔN NGỮ (bỏ tháp thị giác/âm thanh của mô hình
  đa phương thức).
* Dữ liệu dạng hội thoại được chuyển sang prompt–completion: chỉ tính loss trên câu trả lời JSON
  của trợ lý, không học lại system prompt và điều khoản hợp đồng.
* ``--dry-run``: chỉ kiểm định dạng dữ liệu và thống kê độ dài, không cần GPU hay tải mô hình.

Ví dụ (trong container)::

    python train_qlora.py --base Qwen/Qwen3.5-9B \\
        --revision c202236235762e1c871ad0ccb60c8ee5ba337b9a \\
        --train /data/sft/train.jsonl --val /data/sft/val.jsonl --out /out/ct-qwen35-9b-v1
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

NON_TEXT = r".*(vision|visual|audio|multi_modal_projector|mm_projector|embed_vision|patch).*"
ROLES = ("system", "user", "assistant")
EVAL_STEPS = 50


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        msgs = row.get("messages")
        if not msgs or [m["role"] for m in msgs] != list(ROLES):
            raise SystemExit(f"{path}:{n}: cần đúng 3 tin nhắn system, user, assistant")
        json.loads(msgs[-1]["content"])  # câu trả lời phải là JSON hợp lệ
        rows.append({"prompt": msgs[:-1], "completion": msgs[-1:]})
    return rows


def stats(name: str, rows: list[dict]) -> None:
    prompt = [sum(len(m["content"]) for m in r["prompt"]) for r in rows]
    answer = [len(r["completion"][0]["content"]) for r in rows]
    print(
        f"{name}: {len(rows)} mẫu; ký tự prompt trung vị {statistics.median(prompt):.0f}, "
        f"lớn nhất {max(prompt)}; câu trả lời trung vị {statistics.median(answer):.0f}, "
        f"lớn nhất {max(answer)}"
    )


def fit(rows: list[dict], tokenizer, max_len: int, name: str) -> list[dict]:
    """Bỏ mẫu vượt ``max_len`` token (TRL cắt phần cuối, tức cắt mất câu trả lời JSON)."""
    kept = []
    for r in rows:
        # transformers 5 mặc định trả về dict: lấy đúng input_ids, không đếm số khóa của dict
        enc = tokenizer.apply_chat_template(
            r["prompt"] + r["completion"], tokenize=True, return_dict=True
        )
        if len(enc["input_ids"]) <= max_len:
            kept.append(r)
    print(f"{name}: giữ {len(kept)}/{len(rows)} mẫu ≤ {max_len} token")
    return kept


def newest_checkpoint(out: Path) -> Path | None:
    """Checkpoint mới nhất đã ghi xong trong ``out``; None nếu chưa có.

    Trainer ghi ``trainer_state.json`` sau cùng, nên checkpoint bị ngắt giữa chừng sẽ thiếu tệp
    này (hoặc JSON hỏng) và bị bỏ qua.
    """
    found = []
    for p in out.glob("checkpoint-*"):
        step = p.name.removeprefix("checkpoint-")
        if not step.isdigit():
            continue
        try:
            state = json.loads((p / "trainer_state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print(f"Bỏ qua checkpoint chưa ghi xong: {p}")
            continue
        if state.get("global_step") == int(step):
            found.append((int(step), p))
    return max(found)[1] if found else None


def answer_only_trainer(base_cls):
    """SFTTrainer chỉ chiếu ``lm_head`` ở các vị trí mà token kế tiếp thuộc câu trả lời.

    Từ vựng của Qwen3.5 ~248k: với chuỗi ~1.700 token, logits đầy đủ ở float32 đã ~1,7 GB và
    làm RTX 3060 12 GB hết bộ nhớ, trong khi loss chỉ tính trên ~130 token câu trả lời. Mô hình
    nhận ``logits_to_keep`` là tensor chỉ số nên chỉ cần tính logits ở đúng các vị trí đó.
    Loss = tổng cross-entropy / ``num_items_in_batch`` (số token câu trả lời của cả lượt tích lũy
    gradient), giống cách Trainer chuẩn hóa khi mô hình nhận loss kwargs.
    """
    import torch
    import torch.nn.functional as F

    class AnswerOnlyLossTrainer(base_cls):
        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            inputs.pop("_prediction_loss_only", None)
            labels = inputs.pop("labels")
            if labels.size(0) != 1:
                raise ValueError("cần batch 1")
            target = labels[0, 1:]  # vị trí i dự đoán token i+1
            keep = (target != -100).nonzero(as_tuple=True)[0]
            outputs = model(
                input_ids=inputs["input_ids"],
                attention_mask=inputs.get("attention_mask"),
                use_cache=False,
                logits_to_keep=keep,
            )
            logits = outputs.logits[0].float()  # (k, vocab)
            loss = F.cross_entropy(logits, target[keep], reduction="sum")
            denom = num_items_in_batch if num_items_in_batch is not None else keep.numel()
            loss = loss / torch.as_tensor(denom, device=loss.device).clamp(min=1)
            return (loss, outputs) if return_outputs else loss

    return AnswerOnlyLossTrainer


def embeddings_to_cpu(model) -> None:
    """Chuyển bảng embedding đầu vào (đóng băng) sang CPU để dành VRAM cho activation.

    Từ vựng 248k × 4096 ở bf16 là ~2 GB, mà trong WSL container chỉ cấp phát được ~8,5 GB VRAM
    (dù GPU 12 GB). Tra bảng trên CPU rất rẻ; kết quả được chuyển lên GPU. Không lượng tử hóa
    lm_head thay cho cách này: backward qua lớp 4-bit phải giải nén cả ma trận (~1,9 GB tạm).
    """
    import torch
    from torch import nn

    emb = model.get_input_embeddings()
    if getattr(model.config, "tie_word_embeddings", False) or (
        model.get_output_embeddings() is not None
        and model.get_output_embeddings().weight is emb.weight
    ):
        return  # dùng chung trọng số với lm_head: giữ nguyên trên GPU
    device = emb.weight.device

    class CpuEmbedding(nn.Module):
        def __init__(self, inner: nn.Embedding):
            super().__init__()
            # Lưu ngoài danh sách tham số/module con: Trainer gọi model.to(cuda) sẽ không kéo
            # bảng này về GPU. Bảng đóng băng và không nằm trong adapter nên không cần đăng ký.
            self.__dict__["_inner"] = inner.to("cpu").requires_grad_(False)

        @property
        def weight(self):
            return self._inner.weight

        def forward(self, input_ids):
            return self._inner(input_ids.to("cpu")).to(device, non_blocking=True)

    model.set_input_embeddings(CpuEmbedding(emb))
    torch.cuda.empty_cache()


def load_model(base: str, revision: str):
    import torch
    from transformers import AutoModelForCausalLM, BitsAndBytesConfig

    bnb = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.bfloat16,
    )
    kwargs = dict(
        revision=revision,
        quantization_config=bnb,
        dtype=torch.bfloat16,
        device_map={"": 0},
        attn_implementation="sdpa",
        trust_remote_code=False,  # không chạy mã tải về từ repo mô hình
    )
    # Chọn lớp theo cấu hình, KHÔNG thử-rồi-bắt-lỗi: lần nạp hỏng vẫn giữ VRAM và che mất lỗi thật.
    from transformers import MODEL_FOR_CAUSAL_LM_MAPPING, AutoConfig

    config = AutoConfig.from_pretrained(base, revision=revision, trust_remote_code=False)
    if type(config) in MODEL_FOR_CAUSAL_LM_MAPPING:
        return AutoModelForCausalLM.from_pretrained(base, **kwargs)
    # mô hình đa phương thức (…ForConditionalGeneration): nạp đủ rồi chỉ huấn luyện phần chữ
    from transformers import AutoModelForImageTextToText

    return AutoModelForImageTextToText.from_pretrained(base, **kwargs)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="repo Hugging Face, vd Qwen/Qwen3.5-9B")
    ap.add_argument("--revision", required=True, help="SHA commit đã kiểm (không dùng 'main')")
    ap.add_argument("--train", type=Path, required=True)
    ap.add_argument("--val", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--epochs", type=float, default=2.0)
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument(
        "--max-len",
        type=int,
        default=4096,
        help="token; mẫu dài hơn bị BỎ (cắt sẽ mất câu trả lời)",
    )
    ap.add_argument("--batch", type=int, default=1)
    ap.add_argument("--grad-accum", type=int, default=16)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument(
        "--save-steps", type=int, default=EVAL_STEPS, help="số bước giữa hai checkpoint"
    )
    ap.add_argument(
        "--resume",
        action="store_true",
        help="chạy tiếp từ checkpoint mới nhất trong --out (chưa có thì train từ đầu)",
    )
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if len(args.revision) != 40:
        ap.error("--revision phải là SHA commit đủ 40 ký tự")
    if args.save_steps < 1:
        ap.error("--save-steps phải ≥ 1")
    if args.batch != 1:
        ap.error("--batch phải là 1 (loss chỉ tính logits ở vị trí câu trả lời); tăng --grad-accum")
    train, val = load_jsonl(args.train), load_jsonl(args.val)
    stats("train", train)
    stats("val", val)
    if args.dry_run:
        return 0

    checkpoint = newest_checkpoint(args.out) if args.resume else None
    if args.resume:
        print(f"Chạy tiếp từ {checkpoint}" if checkpoint else "Chưa có checkpoint: train từ đầu")
    # transformers chỉ cho chọn checkpoint tốt nhất khi save_steps là bội của eval_steps. Nếu
    # không, giữ nguyên lịch eval và dùng adapter ở bước cuối (Trainer luôn eval ở bước cuối).
    load_best = args.save_steps % EVAL_STEPS == 0

    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoTokenizer
    from trl import SFTConfig, SFTTrainer

    tokenizer = AutoTokenizer.from_pretrained(
        args.base, revision=args.revision, trust_remote_code=False
    )
    train, val = (
        fit(rows, tokenizer, args.max_len, name) for rows, name in ((train, "train"), (val, "val"))
    )
    model = load_model(args.base, args.revision)
    embeddings_to_cpu(model)
    import torch

    print(f"VRAM sau khi nạp mô hình: {torch.cuda.memory_allocated() / 2**30:.2f} GiB")
    lora = LoraConfig(
        r=args.rank,
        lora_alpha=args.alpha,
        lora_dropout=0.05,
        target_modules="all-linear",
        exclude_modules=NON_TEXT,
        task_type="CAUSAL_LM",
    )
    cfg = SFTConfig(
        output_dir=str(args.out),
        num_train_epochs=args.epochs,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_steps=0.03,  # transformers 5: số thực trong [0, 1) là tỉ lệ (thay warmup_ratio)
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        gradient_accumulation_steps=args.grad_accum,
        gradient_checkpointing=True,
        bf16=True,
        max_length=args.max_len,
        completion_only_loss=True,
        eval_strategy="steps",
        eval_steps=EVAL_STEPS,
        save_strategy="steps",
        save_steps=args.save_steps,
        save_total_limit=3,
        load_best_model_at_end=load_best,
        metric_for_best_model="eval_loss",
        logging_steps=10,
        # chỉ cần eval_loss; không gom logits của tập val (mỗi mẫu k × 248k số thực)
        prediction_loss_only=True,
        report_to="none",  # không gửi số liệu ra dịch vụ ngoài
        seed=args.seed,
    )
    trainer = answer_only_trainer(SFTTrainer)(
        model=model,
        args=cfg,
        train_dataset=Dataset.from_list(train),
        eval_dataset=Dataset.from_list(val),
        processing_class=tokenizer,
        peft_config=lora,
    )
    trainer.model.print_trainable_parameters()
    trainer.train(resume_from_checkpoint=str(checkpoint) if checkpoint else None)
    final = args.out / "adapter"
    trainer.save_model(str(final))
    tokenizer.save_pretrained(str(final))
    (final / "training_source.json").write_text(
        json.dumps(
            {
                "base": args.base,
                "revision": args.revision,
                "train": str(args.train),
                "examples": len(train),
                "epochs": args.epochs,
                "lora_rank": args.rank,
                "max_len": args.max_len,
                "best_eval_loss": trainer.state.best_metric,
                "final_step": trainer.state.global_step,
                "loaded_best_checkpoint": load_best,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"Đã lưu adapter: {final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
