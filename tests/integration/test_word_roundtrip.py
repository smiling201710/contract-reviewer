"""Mở file đã xuất bằng chính Microsoft Word (COM) — chỉ chạy cục bộ: ``uv run pytest -m word``."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cr_client.document_engine import CommentRequest, export_comments, normalize_text, parse_docx
from cr_shared.schemas import Span

from tests.conftest import CONTRACTS, contract

ROOT = Path(__file__).resolve().parents[2]


def _word_installed() -> bool:
    if sys.platform != "win32" or not shutil.which("powershell"):
        return False
    import winreg

    try:
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID").Close()
    except OSError:
        return False
    return True


pytestmark = [
    pytest.mark.word,
    pytest.mark.skipif(not _word_installed(), reason="cần Microsoft Word"),
]


def open_in_word(path, out):
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(ROOT / "tools" / "verify_word.ps1"),
            "-Path",
            str(path),
            "-Out",
            str(out),
        ],
        check=True,
        timeout=180,
    )
    return json.loads(out.read_text(encoding="utf-8-sig"))


@pytest.mark.parametrize("name", CONTRACTS)
def test_word_opens_exported_file_with_two_comments(name, tmp_path):
    doc = parse_docx(contract(name))
    long_paras = [p for p in doc.paragraphs if len(p.text) > 30][:3]
    reqs = []
    for i, p in enumerate(long_paras):
        reqs.append(
            CommentRequest(Span(paragraph_id=p.paragraph_id, start=5, end=25), f"Nhận xét {i}")
        )
    table = [p for p in doc.paragraphs if p.in_table and len(p.text) >= 4]
    if table:
        reqs.append(
            CommentRequest(Span(paragraph_id=table[-1].paragraph_id, start=0, end=4), "Ô bảng")
        )
    out = tmp_path / f"{name}_out.docx"
    export_comments(contract(name), reqs, out)

    result = open_in_word(out, tmp_path / "word.json")
    assert result["opened"] and not result["error"]
    assert len(result["comments"]) == len(reqs) >= 2
    by_text = {c["text"]: c["scope"] for c in result["comments"]}
    for r in reqs:
        para = doc.by_id()[r.span.paragraph_id].text
        assert normalize_text(by_text[r.text]) == normalize_text(para[r.span.start : r.span.end])
