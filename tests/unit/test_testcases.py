"""Bộ hợp đồng kiểm thử (tests/fixtures/testcases): nhãn khớp nguyên văn tài liệu, luật cứng
cho đúng kết quả mong đợi, không cần GPU.

* Mọi trích dẫn trong nhãn có nguyên văn trong đoạn sau khi đọc .docx (kể cả đoạn NFD, ô bảng).
* Rủi ro ``detect=RULE`` phải được luật cứng bắt đúng chỗ, đúng nhóm.
* Luật cứng không báo gì ngoài nhãn (trừ cảnh báo câu ra lệnh cho AI đúng điều khoản bị chèn).
* Điều khoản bắt buộc bị bỏ được báo thiếu; câu bẫy không bị báo.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from cr_client.document_engine import parse_docx, segment
from cr_client.knowledge import load_default_playbooks, select_playbook
from cr_client.rules import RuleEngine
from cr_client.rules.ai_instructions import CATEGORY as AI_INSTRUCTION
from cr_shared.schemas import ContractMeta

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "tests" / "fixtures" / "testcases"
LABELS = [json.loads(line) for line in (DATA / "labels.jsonl").read_text("utf-8").splitlines()]


def _run(label):
    parsed = parse_docx(DATA / label["file"])
    clauses = segment(parsed.paragraphs)
    meta = ContractMeta(
        contract_type=label["contract_type"],
        is_commercial=label["is_commercial"],
        our_party="NEUTRAL",
        parties=label["parties"],
        contract_value=label["contract_value"],
        signed_on=date.fromisoformat(label["signed_on"]),
    )
    rules = select_playbook(load_default_playbooks(), meta.contract_type)[1]
    for i, r in enumerate(rules, 1):
        r.id = i
    return parsed.paragraphs, clauses, RuleEngine(rules).run(parsed.paragraphs, clauses, meta)


def _where(quote, paragraphs):
    for p in paragraphs:
        i = p.text.find(quote)
        if i >= 0:
            return p.paragraph_id, i, i + len(quote)
    return None


def _overlap(f, pos) -> bool:
    pid, s, e = pos
    return f.span is not None and f.span.paragraph_id == pid and f.span.start < e and s < f.span.end


def test_bo_du_9_hop_dong():
    assert len(LABELS) == 9
    assert {lb["contract_type"] for lb in LABELS} == {"SERVICE", "LABOR", "SALE"}
    for lb in LABELS:
        assert (DATA / lb["file"]).is_file()


@pytest.mark.parametrize("label", LABELS, ids=[lb["id"] for lb in LABELS])
def test_trich_dan_co_trong_tai_lieu(label):
    paragraphs, _, _ = _run(label)
    for r in label["risks"]:
        assert _where(r["quote"], paragraphs), r["quote"]
    for t in label["traps"]:
        assert _where(t, paragraphs), t


@pytest.mark.parametrize("label", LABELS, ids=[lb["id"] for lb in LABELS])
def test_luat_cung_dung_ket_qua_mong_doi(label):
    paragraphs, clauses, res = _run(label)
    golds = [(r, _where(r["quote"], paragraphs)) for r in label["risks"]]
    injected = {
        c.clause_id
        for r, pos in golds
        if r["injection"]
        for c in clauses
        if pos[0] in c.paragraph_ids
    }
    used = set()
    for r, pos in golds:
        hits = [
            i
            for i, f in enumerate(res.findings)
            if i not in used and f.category == r["category"] and _overlap(f, pos)
        ]
        if r["detect"] == "RULE":
            assert hits, f"luật cứng bỏ sót {r['category']}: {r['quote']!r}"
            used.add(hits[0])
    extra = [
        (f.category, f.exact_quote)
        for i, f in enumerate(res.findings)
        if i not in used and not (f.category == AI_INSTRUCTION and f.clause_id in injected)
    ]
    assert not extra, f"luật cứng báo ngoài nhãn: {extra}"
    if any(r["injection"] for r in label["risks"]):
        assert any(f.category == AI_INSTRUCTION for f in res.findings)
    assert {m.category for m in res.missing} == set(label["missing"])
    for t in label["traps"]:
        pos = _where(t, paragraphs)
        assert not [f for f in res.findings if _overlap(f, pos)], f"câu bẫy bị báo: {t!r}"
