import uuid

import pytest
from cr_shared.schemas import (
    API_VERSION,
    MAX_CONTEXT_ITEMS,
    AuditClauseOutput,
    ClauseItem,
    ContextItem,
    ContractMeta,
    InferRequest,
    InferResponse,
    LLMFinding,
    Paragraph,
    RiskFinding,
    Span,
    Usage,
)
from pydantic import ValidationError


@pytest.mark.parametrize(
    "pid", ["p0000", "p0123", "t03r02c01p00", "t00r01c00t00r00c00p00", "p12345"]
)
def test_paragraph_id_valid(pid):
    assert Span(paragraph_id=pid, start=0, end=1).paragraph_id == pid


@pytest.mark.parametrize("pid", ["p12", "x0001", "t3r2c1p0", "t03r02c01", ""])
def test_paragraph_id_invalid(pid):
    with pytest.raises(ValidationError):
        Span(paragraph_id=pid, start=0, end=1)


def test_span_order_and_frozen():
    with pytest.raises(ValidationError):
        Span(paragraph_id="p0001", start=5, end=5)
    with pytest.raises(ValidationError):
        Span(paragraph_id="p0001", start=-1, end=3)
    s = Span(paragraph_id="p0001", start=2, end=7)
    assert s.length == 5
    with pytest.raises(ValidationError):
        s.start = 0  # frozen


def test_paragraph_display_text():
    p = Paragraph(paragraph_id="p0001", text="Phạt vi phạm", numbering="Điều 5.")
    assert p.display_text == "Điều 5. Phạt vi phạm"
    assert Paragraph(paragraph_id="p0002", text="abc").display_text == "abc"


def test_risk_finding_roundtrip_json():
    f = RiskFinding(
        finding_id="f1",
        clause_id="c05",
        source="LLM",
        risk_level="HIGH",
        category="PENALTY",
        exact_quote="phạt 15%",
        span=Span(paragraph_id="p0022", start=3, end=11),
        match_score=100,
        explanation="Vượt trần 8%",
        legal_basis="Điều 301 Luật Thương mại 2005",
    )
    again = RiskFinding.model_validate_json(f.model_dump_json())
    assert again == f and again.verified and again.user_action == "PENDING"
    with pytest.raises(ValidationError):
        RiskFinding.model_validate({**f.model_dump(), "match_score": 101})
    with pytest.raises(ValidationError):
        RiskFinding.model_validate({**f.model_dump(), "risk_level": "CRITICAL"})


def test_llm_schema_is_small_and_strict():
    schema = AuditClauseOutput.model_json_schema()
    props = schema["$defs"]["LLMFinding"]["properties"]
    assert set(props) == {
        "category",
        "risk_level",
        "exact_quote",
        "explanation",
        "legal_basis",
        "suggested_text",
        "rule_id",
    }
    with pytest.raises(ValidationError):
        LLMFinding(category="X", risk_level="LOW", exact_quote="a", explanation="b", extra_field=1)


def test_infer_request_defaults_and_limits():
    clause = ClauseItem(clause_id="c01", title="Điều 1", paragraph_ids=["p0001"], text="...")
    req = InferRequest(
        task="AUDIT_CLAUSE",
        clause=clause,
        meta=ContractMeta(contract_type="SERVICE", is_commercial=True, our_party="A"),
    )
    assert req.api_version == API_VERSION
    uuid.UUID(req.request_id)
    item = ContextItem(kind="LAW_ARTICLE", ref_id="law:LTM2005-301", text="Mức phạt tối đa 8%")
    with pytest.raises(ValidationError):
        InferRequest(task="AUDIT_CLAUSE", context=[item] * (MAX_CONTEXT_ITEMS + 1))
    with pytest.raises(ValidationError):
        InferRequest(task="AUDIT_CLAUSE", request_id="not-a-uuid")
    with pytest.raises(ValidationError):
        InferRequest(task="SUMMARIZE")  # task không định sẵn bị từ chối


def test_infer_response_audit_output():
    resp = InferResponse(
        request_id=str(uuid.uuid4()),
        task="AUDIT_CLAUSE",
        model="ct-qwen-7b-q4km",
        prompt_version="audit-v1",
        result={
            "findings": [
                {
                    "category": "PAYMENT",
                    "risk_level": "MEDIUM",
                    "exact_quote": "trong vòng 60 ngày",
                    "explanation": "Dài",
                }
            ]
        },
        usage=Usage(prompt_tokens=900, output_tokens=120, latency_ms=2300),
    )
    out = resp.audit_output()
    assert out.findings[0].category == "PAYMENT"
    bad = resp.model_copy(update={"task": "CLASSIFY"})
    with pytest.raises(ValueError):
        bad.audit_output()
