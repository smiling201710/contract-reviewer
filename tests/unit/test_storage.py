"""Module 5: SQLite + SQLAlchemy + Alembic + sqlite-vec."""

import sqlite3

import pytest
from alembic import command
from cr_client.knowledge import Playbook, PlaybookRule, load_default_playbooks
from cr_client.storage.db import alembic_config, create_db_engine, migrate
from cr_client.storage.store import open_storage
from cr_shared.schemas import MissingClause, RiskFinding, Span
from sqlalchemy import inspect, text

from tests.conftest import load


def test_migration_matches_models_and_is_reversible(tmp_path):
    engine = create_db_engine(tmp_path / "a.db")
    migrate(engine)
    cfg = alembic_config(engine)
    command.check(cfg)  # ném lỗi nếu model và migration lệch nhau
    tables = set(inspect(engine).get_table_names())
    assert {
        "documents",
        "playbooks",
        "playbook_rules",
        "law_articles",
        "review_sessions",
        "risk_findings",
        "knowledge_embeddings",
        "llm_cache",
        "app_settings",
    } <= tables
    command.downgrade(cfg, "base")
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}
    command.upgrade(cfg, "head")
    engine.dispose()


def test_pragmas_and_sqlite_vec_loaded(storage):
    with storage.engine.connect() as c:
        assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert c.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert c.execute(text("SELECT vec_version()")).scalar().startswith("v0.1")


def test_seed_once_and_reopen(tmp_path):
    s = open_storage(tmp_path)
    assert [p.name for p in s.playbooks.list()] == [
        "Chung",
        "Hợp đồng dịch vụ",
        "Hợp đồng mua bán hàng hóa",
        "Hợp đồng lao động",
        "Thỏa thuận bảo mật (NDA)",
    ]
    assert len(s.laws.list()) == 24 and all(a.status == "IN_FORCE" for a in s.laws.list())
    assert all(a.checked_on and a.source_url for a in s.laws.list())
    s.close()
    s = open_storage(tmp_path)  # mở lại không nạp trùng
    assert s.playbooks.count() == 5
    s.close()


def test_reopen_replaces_bundled_law_text(tmp_path):
    """Bản điều luật cũ (vd tóm tắt chưa kiểm) được thay bằng bản đi kèm khi mở lại."""
    s = open_storage(tmp_path)
    old = s.laws.list()[0].model_copy(update={"text": "tóm tắt cũ", "status": "UNVERIFIED"})
    s.laws.upsert_many([old])
    s.close()
    s = open_storage(tmp_path)
    again = {a.code: a for a in s.laws.list()}[old.code]
    assert again.text != "tóm tắt cũ" and again.status == "IN_FORCE" and again.id == old.id
    assert len(s.laws.list()) == 24
    s.close()


def test_playbook_crud_bumps_version(storage):
    repo = storage.playbooks
    pb = repo.create(
        Playbook(
            name="Thử",
            contract_type="NDA",
            rules=[
                PlaybookRule(
                    category="X", rule_title="Quy tắc X", standard_position="chuẩn", params={"a": 1}
                )
            ],
        )
    )
    assert pb.version == 1 and pb.rules[0].params == {"a": 1}
    r = repo.add_rule(pb.id, PlaybookRule(category="Y", rule_title="Y", standard_position="y"))
    assert repo.get(pb.id).version == 2
    repo.update_rule(r.model_copy(update={"standard_position": "y2", "enabled": False}))
    got = repo.get(pb.id)
    assert got.version == 3 and got.rules[1].standard_position == "y2" and not got.rules[1].enabled
    repo.delete_rule(r.id)
    assert repo.get(pb.id).version == 4 and len(repo.get(pb.id).rules) == 1
    with pytest.raises(KeyError):
        repo.update_rule(r)


def test_vector_index_knn_and_staleness(storage):
    v = storage.vectors
    v.put(
        "m1",
        [
            ("PLAYBOOK_RULE", 1, "a", [1, 0, 0]),
            ("PLAYBOOK_RULE", 2, "b", [0.6, 0.8, 0]),
            ("LAW_ARTICLE", 3, "c", [0, 0, 1]),
        ],
    )
    v.put("m2", [("PLAYBOOK_RULE", 1, "a", [0, 1, 0])])
    hits = v.search("m1", [1, 0.1, 0], k=2)
    assert [(k, i) for k, i, _ in hits] == [("PLAYBOOK_RULE", 1), ("PLAYBOOK_RULE", 2)]
    assert hits[0][2] > hits[1][2] > 0.6
    assert [i for _, i, _ in v.search("m1", [1, 0, 0], allowed={("LAW_ARTICLE", 3)})] == [3]  # lọc
    assert [i for _, i, _ in v.search("m2", [1, 0, 0])] == [1]  # tách theo model
    stale = v.stale_items(
        "m1", [("PLAYBOOK_RULE", 1, "a"), ("PLAYBOOK_RULE", 2, "b đổi"), ("LAW_ARTICLE", 9, "x")]
    )
    assert [(k, i) for k, i, _ in stale] == [("PLAYBOOK_RULE", 2), ("LAW_ARTICLE", 9)]


def _finding(fid, action="PENDING", span=True):
    return RiskFinding(
        finding_id=fid,
        clause_id="c01",
        source="RULE",
        risk_level="HIGH",
        category="PENALTY",
        rule_id=None,
        exact_quote="phạt 15%",
        explanation="x",
        user_action=action,
        span=Span(paragraph_id="p0022", start=5, end=13) if span else None,
    )


def test_session_lifecycle_and_cascade(storage, contracts_dir):
    paras, clauses = load("hd_dich_vu")
    doc_id = storage.documents.upsert(
        "hd.docx", "h" * 64, "C:/x.docx", paras, clauses, ["cảnh báo"]
    )
    assert storage.documents.upsert("hd2.docx", "h" * 64, "C:/x.docx", paras, clauses, []) == doc_id
    stored = storage.documents.get(doc_id)
    assert (
        stored.file_name == "hd2.docx" and stored.paragraphs == paras and stored.clauses == clauses
    )

    sid = storage.sessions.start(doc_id, "FAKE")
    storage.sessions.set_meta(sid, "SERVICE", True, "A", None, None)
    storage.sessions.add_findings(sid, [_finding("r001"), _finding("f002", span=False)])
    storage.sessions.update_action(sid, "r001", "EDITED", "phạt 8%")
    storage.sessions.finish(
        sid,
        "COMPLETED",
        missing=[MissingClause(category="DISPUTE", reason="x", risk_level="MEDIUM")],
        warnings=["w"],
        model="m",
        prompt_version="p",
    )
    s = storage.sessions.get(sid)
    assert s.status == "COMPLETED" and s.contract_type == "SERVICE" and s.warnings == ["w"]
    assert [(f.finding_id, f.user_action, f.final_text) for f in s.findings] == [
        ("r001", "EDITED", "phạt 8%"),
        ("f002", "PENDING", None),
    ]
    assert (
        s.findings[0].span == Span(paragraph_id="p0022", start=5, end=13)
        and s.findings[1].span is None
    )
    assert [m.category for m in s.missing] == ["DISPUTE"]
    summary = storage.sessions.list()[0]
    assert summary.counts == {"HIGH": 2, "MEDIUM": 0, "LOW": 0} and summary.file_name == "hd2.docx"
    with pytest.raises(KeyError):
        storage.sessions.update_action(sid, "khong-co", "ACCEPTED", None)
    with pytest.raises(Exception, match="UNIQUE"):  # finding_id duy nhất trong phiên
        storage.sessions.add_findings(sid, [_finding("r001")])

    storage.sessions.delete(sid)
    with storage.engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM risk_findings")).scalar() == 0  # cascade


def test_interrupted_sessions_are_marked_failed(tmp_path):
    s = open_storage(tmp_path)
    paras, clauses = load("hd_mua_ban")
    doc = s.documents.upsert("a.docx", "a" * 64, "x", paras, clauses, [])
    sid = s.sessions.start(doc, "FAKE")
    s.close()
    s = open_storage(tmp_path)
    assert s.sessions.get(sid).status == "FAILED"
    s.close()


def test_cache_and_settings(storage):
    assert storage.cache.get("k") is None
    storage.cache.put("k", "AUDIT_CLAUSE", "{}")
    storage.cache.put("k", "AUDIT_CLAUSE", '{"a":1}')
    assert storage.cache.get("k") == '{"a":1}' and storage.cache.clear() == 1
    storage.settings.set("backend", "HOST")
    storage.settings.set("backend", "FAKE")
    assert storage.settings.get("backend") == "FAKE" and storage.settings.get("x", "d") == "d"


def test_rule_delete_keeps_findings(storage):
    pb = storage.playbooks.list()[0]
    rule = pb.rules[0]
    paras, clauses = load("hd_dich_vu")
    doc = storage.documents.upsert("a.docx", "b" * 64, "x", paras, clauses, [])
    sid = storage.sessions.start(doc, "FAKE")
    storage.sessions.add_findings(sid, [_finding("r001").model_copy(update={"rule_id": rule.id})])
    storage.playbooks.delete_rule(rule.id)
    assert storage.sessions.get(sid).findings[0].rule_id is None  # ON DELETE SET NULL


def test_database_file_is_plain_sqlite(storage):
    """Tệp app.db mở được bằng sqlite3 chuẩn (sao lưu/kiểm tra dễ)."""
    con = sqlite3.connect(storage.data_dir / "app.db")
    assert con.execute("SELECT count(*) FROM playbooks").fetchone()[0] == 5
    con.close()


def _open_with_v1_playbooks(tmp_path):
    """Dữ liệu của bản ứng dụng cũ: Playbook mặc định phiên bản 1, chưa ghi số phiên bản."""
    s = open_storage(tmp_path, seed=False)
    for pb in load_default_playbooks(1):
        s.playbooks.create(pb)
    return s


def _rules(s, contract_type):
    pb = next(p for p in s.playbooks.list() if p.contract_type == contract_type)
    return {(r.category, r.rule_title): r for r in pb.rules}


def test_old_playbooks_are_upgraded_without_losing_user_changes(tmp_path):
    s = _open_with_v1_playbooks(tmp_path)
    general, service = _rules(s, "OTHER"), _rules(s, "SERVICE")
    penalty = general[("PENALTY", "Mức phạt vi phạm")]
    renewal = general[("AUTO_RENEWAL", "Tự động gia hạn")]
    payment = service[("PAYMENT", "Thời hạn thanh toán")]
    s.playbooks.update_rule(payment.model_copy(update={"params": {**payment.params, "max": 20}}))
    s.playbooks.update_rule(renewal.model_copy(update={"enabled": False}))
    s.playbooks.delete_rule(general[("LIABILITY", "Loại trừ trách nhiệm")].id)
    s.close()

    s = open_storage(tmp_path)
    new = {pb.contract_type: pb for pb in load_default_playbooks()}
    general, service = _rules(s, "OTHER"), _rules(s, "SERVICE")
    got = general[("PENALTY", "Mức phạt vi phạm")]
    assert got.id == penalty.id and got.params != penalty.params  # mặc định cũ → mới
    assert got.params == new["OTHER"].rules[3].params
    got = general[("AUTO_RENEWAL", "Tự động gia hạn")]
    assert not got.enabled and got.params != renewal.params  # cập nhật mà vẫn tắt
    assert service[("PAYMENT", "Thời hạn thanh toán")].params == {**payment.params, "max": 20}
    assert ("LIABILITY", "Loại trừ trách nhiệm") not in general  # đã xóa thì không thêm lại
    assert ("INTELLECTUAL_PROPERTY", "Quyền sở hữu trí tuệ") in general
    assert len(_rules(s, "NDA")) == len(new["NDA"].rules)

    # chỉ nâng cấp một lần: quy tắc mới mà người dùng xóa thì mở lại vẫn mất
    s.playbooks.delete_rule(general[("INTELLECTUAL_PROPERTY", "Quyền sở hữu trí tuệ")].id)
    s.close()
    s = open_storage(tmp_path)
    assert ("INTELLECTUAL_PROPERTY", "Quyền sở hữu trí tuệ") not in _rules(s, "OTHER")
    assert s.playbooks.count() == 5
    s.close()


def test_untouched_old_playbooks_become_the_new_defaults(tmp_path):
    _open_with_v1_playbooks(tmp_path).close()
    s = open_storage(tmp_path)

    def content(playbooks):
        return [
            (pb.name, [r.model_dump(exclude={"id", "playbook_id"}) for r in pb.rules])
            for pb in playbooks
        ]

    assert content(s.playbooks.list()) == content(load_default_playbooks())
    s.close()
