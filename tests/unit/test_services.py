import asyncio
import json
import shutil

import pytest
from cr_client.ai_agent.fake_host import FakeHostClient
from cr_client.ai_agent.host_client import HttpHostClient
from cr_client.ai_agent.pipeline import PipelineInput
from cr_client.services import ConnectionSettings, PlaybookError

from tests.conftest import contract


def test_settings_roundtrip_and_token_in_secret_store(ctx):
    s = ctx.settings
    assert s.load() == ConnectionSettings()
    conf = ConnectionSettings(
        backend="HOST",
        host_url="https://gpu.noi-bo:8443",
        client_id="pc-07",
        ca_cert="C:/ca.pem",
        concurrency=3,
    )
    s.save(conf, token="bí-mật")
    assert s.load() == conf and s.has_token("pc-07")
    # token không nằm trong SQLite
    with ctx.storage.engine.connect() as c:
        dump = "\n".join(str(r) for r in c.exec_driver_sql("SELECT * FROM app_settings"))
    assert "bí-mật" not in dump
    assert s.secrets.get("host-token:pc-07") == "bí-mật"
    s.save(conf, token="")  # xóa token
    assert not s.has_token("pc-07")


def test_settings_validation_and_host_factory(ctx):
    s = ctx.settings
    with pytest.raises(ValueError, match="HTTPS"):
        s.save(ConnectionSettings(backend="HOST", host_url="http://10.0.0.5:8000"))
    with pytest.raises(ValueError, match="song song"):
        s.save(ConnectionSettings(concurrency=0))
    assert isinstance(s.make_host(), FakeHostClient)
    conf = ConnectionSettings(backend="HOST", host_url="http://127.0.0.1:8765", client_id="c")
    with pytest.raises(ValueError, match="token"):
        s.make_host(conf)
    s.save(conf, token="t")
    host = s.make_host()
    assert isinstance(host, HttpHostClient) and host.url == "http://127.0.0.1:8765"
    asyncio.run(host.aclose())


def test_review_service_persists_and_reopens_without_original(ctx, tmp_path):
    src = tmp_path / "hop_dong.docx"
    shutil.copy(contract("hd_dich_vu"), src)
    svc = ctx.review
    doc = svc.load_document(src)
    assert doc.document_id is not None
    stored_copy = ctx.storage.documents_dir / f"{doc.parsed.file_hash}.docx"
    assert stored_copy.exists()

    pipeline = svc.make_pipeline()
    pipeline.host = FakeHostClient()  # không trễ
    sid = svc.start_session(doc, "FAKE", None)
    result = asyncio.run(pipeline.run(PipelineInput(doc.paragraphs, doc.clauses)))
    svc.record_meta(sid, result.meta)
    svc.record_findings(sid, result.findings)
    edited = result.findings[0].model_copy(
        update={"user_action": "EDITED", "final_text": "phạt 8%"}
    )
    svc.record_action(sid, edited)
    svc.finish_session(sid, "COMPLETED", missing=result.missing, model=result.model)

    src.unlink()  # tệp gốc bị xóa
    doc2, sess = svc.open_session(sid)
    assert doc2.name == "hop_dong.docx" and doc2.path == stored_copy
    assert doc2.paragraphs == doc.paragraphs and doc2.clauses == doc.clauses
    assert sess.findings[0].final_text == "phạt 8%" and len(sess.findings) == len(result.findings)
    assert [m.category for m in sess.missing] == ["FORCE_MAJEURE", "DISPUTE"]
    out = tmp_path / "xuat.docx"
    assert svc.export_word(doc2, sess.findings, out) == 1  # chỉ cái đã duyệt (EDITED)
    assert svc.default_export_path(doc2).name == "hop_dong_ra_soat.docx"
    assert ctx.storage.documents_dir not in svc.default_export_path(doc2).parents
    assert [h.id for h in svc.history()] == [sid]
    svc.delete_session(sid)
    assert svc.history() == []


def test_playbook_service_import_export(ctx, tmp_path):
    ps = ctx.playbooks
    out = tmp_path / "pb.json"
    ps.export_json(out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["format"] == "contract-reviewer/playbooks@1" and len(data["playbooks"]) == 5
    assert "id" not in data["playbooks"][0] and "id" not in data["playbooks"][0]["rules"][0]

    data["playbooks"][1]["rules"][0]["params"]["max"] = 20  # nới ngưỡng thanh toán dịch vụ
    out.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    after = ps.import_json(out)
    assert [p.version for p in after] == [2, 2, 2, 2, 2]
    assert ps.list()[1].rules[0].params["max"] == 20

    bad = tmp_path / "bad.json"
    for payload, msg in [
        ({"format": "khac"}, "định dạng"),
        ({"format": "contract-reviewer/playbooks@1", "playbooks": [{"name": "x"}]}, "không hợp lệ"),
        ({"format": "contract-reviewer/playbooks@1", "playbooks": []}, "Chung"),
    ]:
        bad.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(PlaybookError, match=msg):
            ps.import_json(bad)
    bad.write_text("{không phải json", encoding="utf-8")
    with pytest.raises(PlaybookError, match="đọc"):
        ps.import_json(bad)
    assert ps.list()[1].rules[0].params["max"] == 20  # nhập lỗi không làm mất dữ liệu


def test_playbook_rule_validation(ctx):
    ps = ctx.playbooks
    rule = ps.list()[0].rules[3]  # PENALTY number_limit
    with pytest.raises(PlaybookError, match="1 nhóm"):
        ps.update_rule(
            rule.model_copy(update={"params": {**rule.params, "pattern": r"phạt (\d+)(%)"}})
        )
    with pytest.raises(PlaybookError, match="chính quy"):
        ps.update_rule(rule.model_copy(update={"params": {**rule.params, "pattern": r"phạt (\d+"}}))
    with pytest.raises(PlaybookError, match="check"):
        ps.update_rule(rule.model_copy(update={"params": {"check": "magic"}}))
    updated = ps.update_rule(rule.model_copy(update={"params": {**rule.params, "max": 5}}))
    assert updated.params["max"] == 5
    ps.set_enabled(updated, False)
    assert not ps.list()[0].rules[3].enabled
    ps.reset_defaults()
    assert ps.list()[0].rules[3].params["max"] == 8 and ps.list()[0].rules[3].enabled
