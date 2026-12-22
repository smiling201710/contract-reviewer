# syntax=docker/dockerfile:1
# Môi trường fine-tune QLoRA. Ngữ cảnh build: host/finetune (chỉ vài tệp nhỏ).
# Image chính thức của PyTorch, ghim digest (đã đối chiếu Docker Hub và registry-1.docker.io).
# CUDA 12.6: khớp driver 560.94 của máy host (tối đa CUDA 12.6).
FROM pytorch/pytorch:2.14.1-cuda12.6-cudnn9-runtime@sha256:1262abc856a428933c0477b4be87079173a0b087b7691c47fcb396b7b5775c56

RUN python -c "import sys; assert sys.version_info[:2] == (3, 12), sys.version"

# Đúng danh sách gói đã khóa kèm hash; --no-deps để không kéo thêm gì ngoài danh sách
# (torch/CUDA dùng bản có sẵn trong image), rồi pip check để chắc đủ phụ thuộc. Ngoại lệ duy
# nhất: ``spin`` (công cụ dev có sẵn trong image, không gói nào cần) đòi click<8.4.
# Python của image bị đánh dấu externally-managed (PEP 668): cài vào venv riêng, dùng
# --system-site-packages để venv vẫn thấy torch có sẵn ở /usr/local/lib/python3.12/dist-packages.
COPY requirements.txt /tmp/requirements.txt
# Image không có ensurepip: tạo venv không kèm pip, gọi pip có sẵn qua python của venv (pip cài
# vào môi trường của trình thông dịch đang chạy nó, tức /opt/venv).
RUN python -m venv --without-pip --system-site-packages /opt/venv \
 && /opt/venv/bin/python -m pip install --no-cache-dir --no-deps --require-hashes \
      -r /tmp/requirements.txt \
 && { /opt/venv/bin/python -m pip check > /tmp/pipcheck.txt || true; } \
 && cat /tmp/pipcheck.txt \
 && ! grep -v '^spin ' /tmp/pipcheck.txt | grep -v '^No broken requirements' | grep -q . \
 && /opt/venv/bin/python -c "import torch, transformers, peft, trl, bitsandbytes; print(torch.__version__)"
ENV PATH=/opt/venv/bin:$PATH

# llama.cpp chỉ để lấy convert_lora_to_gguf.py; ghim theo SHA commit của tag b13171
# (phát hành bởi github-actions[bot] của ggml-org, 11/12/2026).
ADD https://github.com/ggml-org/llama.cpp.git#88405c1afe4557e6e90e078650d94d61a3a568aa /opt/llama.cpp

RUN useradd --uid 10001 --create-home trainer && mkdir -p /cache /out \
 && chown trainer /cache /out
USER 10001
WORKDIR /work
COPY --chown=10001 train_qlora.py download_base.py export_ollama.py merge_lora.py ./

# container chạy read_only: mọi bộ đệm ghi vào /tmp (tmpfs) hoặc /cache (volume)
ENV HOME=/tmp \
    TRITON_CACHE_DIR=/tmp/triton \
    HF_HOME=/cache/hf \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TRANSFORMERS_NO_ADVISORY_WARNINGS=1 \
    PYTHONUNBUFFERED=1
ENTRYPOINT ["python"]
