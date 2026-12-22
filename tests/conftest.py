from __future__ import annotations

import os
from pathlib import Path

import pytest

# Chạy test giao diện không cần màn hình (CI); đặt trước khi Qt được import.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

FIXTURES = Path(__file__).parent / "fixtures" / "contracts"
CONTRACTS = ["hd_dich_vu", "hd_mua_ban", "hd_lao_dong"]


@pytest.fixture
def contracts_dir() -> Path:
    return FIXTURES


def contract(name: str, word: bool = False) -> Path:
    return FIXTURES / (f"{name}_word.docx" if word else f"{name}.docx")


@pytest.fixture
def ctx(tmp_path):
    """Ngữ cảnh ứng dụng đầy đủ trên thư mục dữ liệu tạm, token lưu trong bộ nhớ."""
    from cr_client.context import AppContext
    from cr_client.services import MemorySecretStore

    context = AppContext.open(tmp_path / "data", secrets=MemorySecretStore())
    yield context
    context.close()


@pytest.fixture
def storage(ctx):
    return ctx.storage


def load(name: str):
    """(đoạn, điều khoản) của một hợp đồng mẫu."""
    from cr_client.services import ReviewService

    doc = ReviewService().load_document(contract(name))
    return doc.paragraphs, doc.clauses


def doc_from_texts(texts: list[str]):
    """Tài liệu tự dựng từ danh sách câu: mỗi câu một đoạn, tách điều khoản bằng segmenter thật."""
    from cr_client.document_engine import segment
    from cr_shared.schemas import Paragraph

    paras = [Paragraph(paragraph_id=f"p{i:04d}", text=t) for i, t in enumerate(texts)]
    return paras, segment(paras)


def answer_party_a(question):
    """Trả lời interrupt "xác nhận thông tin hợp đồng" như người dùng chọn Bên A."""
    return question.proposed.model_copy(update={"our_party": "A"})
