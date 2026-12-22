"""Cấu hình gateway, đọc từ biến môi trường (docker compose / dòng lệnh)."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


class Settings(BaseModel):
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3.5:9b"  # tag Ollama của mô hình sinh (gốc hoặc đã gắn adapter)
    embed_model: str = "bge-m3"
    adapter_version: str | None = None  # None = mô hình gốc, chưa fine-tune
    tokens_file: Path = Path("tokens.txt")  # mỗi dòng: client_id:sha256(token)
    parallel: int = Field(default=2, ge=1, le=8)  # khớp OLLAMA_NUM_PARALLEL
    max_queue: int = Field(default=16, ge=0)  # số yêu cầu chờ tối đa, vượt -> 503 BUSY
    num_ctx: int = Field(default=8192, ge=2048)
    max_body_bytes: int = Field(default=512 * 1024, ge=1024)
    max_retries: int = Field(default=2, ge=0, le=5)  # thử lại khi mô hình trả sai schema
    request_timeout: float = Field(default=170.0, gt=0)  # < timeout 180 s của client
    keep_alive: str = "30m"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ if env is None else env)
        mapping = {
            "ollama_url": "CR_OLLAMA_URL",
            "model": "CR_MODEL",
            "embed_model": "CR_EMBED_MODEL",
            "adapter_version": "CR_ADAPTER_VERSION",
            "tokens_file": "CR_TOKENS_FILE",
            "parallel": "CR_PARALLEL",
            "max_queue": "CR_MAX_QUEUE",
            "num_ctx": "CR_NUM_CTX",
            "max_body_bytes": "CR_MAX_BODY_BYTES",
            "max_retries": "CR_MAX_RETRIES",
            "request_timeout": "CR_REQUEST_TIMEOUT",
            "keep_alive": "CR_KEEP_ALIVE",
        }
        values = {k: env[v] for k, v in mapping.items() if env.get(v)}
        return cls.model_validate(values)
