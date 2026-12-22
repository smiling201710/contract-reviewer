"""Mở kho dữ liệu của ứng dụng: tạo thư mục, nâng cấp lược đồ, nạp dữ liệu mặc định lần đầu."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import Engine

from ..ai_agent.checkpoint import CHECKPOINT_DB, delete_threads
from ..knowledge import (
    DEFAULT_PLAYBOOKS_VERSION,
    Playbook,
    PlaybookRule,
    load_default_laws,
    load_default_playbooks,
)
from .db import create_db_engine, make_session_factory, migrate
from .repositories import (
    CacheRepo,
    ChatRepo,
    DocumentRepo,
    LawRepo,
    PlaybookRepo,
    SessionRepo,
    SettingsRepo,
    VectorIndex,
)

DB_NAME = "app.db"
PLAYBOOKS_KEY = "playbooks.defaults_version"


@dataclass
class Storage:
    data_dir: Path
    engine: Engine
    documents: DocumentRepo = field(init=False)
    playbooks: PlaybookRepo = field(init=False)
    laws: LawRepo = field(init=False)
    vectors: VectorIndex = field(init=False)
    sessions: SessionRepo = field(init=False)
    chat: ChatRepo = field(init=False)
    cache: CacheRepo = field(init=False)
    settings: SettingsRepo = field(init=False)

    def __post_init__(self) -> None:
        factory = make_session_factory(self.engine)
        self.documents = DocumentRepo(factory)
        self.playbooks = PlaybookRepo(factory)
        self.laws = LawRepo(factory)
        self.vectors = VectorIndex(factory)
        self.sessions = SessionRepo(factory)
        self.chat = ChatRepo(factory)
        self.cache = CacheRepo(factory)
        self.settings = SettingsRepo(factory)

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    def store_copy(self, source: Path, file_hash: str) -> Path:
        """Chép tệp gốc vào thư mục dữ liệu (tên theo mã băm) để mở lại lịch sử khi tệp gốc mất."""
        self.documents_dir.mkdir(parents=True, exist_ok=True)
        target = self.documents_dir / f"{file_hash}{source.suffix.lower()}"
        if not target.exists():
            shutil.copy2(source, target)
        return target

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_NAME

    @property
    def checkpoint_path(self) -> Path:
        return self.data_dir / CHECKPOINT_DB

    def delete_session(self, session_id: int) -> None:
        """Xóa phiên + mọi dữ liệu nội dung đi kèm (rủi ro, hội thoại, checkpoint trong
        checkpoints.db) và tài liệu nếu không còn phiên nào dùng (cả bản sao .docx). Sau đó ghi
        WAL vào tệp chính để nội dung đã xóa không còn trong tệp -wal."""
        document_id = self.sessions.delete(session_id)
        delete_threads(self.checkpoint_path, [f"review:{session_id}", f"qa:{session_id}"])
        if document_id is not None:
            path = self.documents.delete_if_unused(document_id)
            if path:
                Path(path).unlink(missing_ok=True)
        with self.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")

    def close(self) -> None:
        self.engine.dispose()


def _content(rule: PlaybookRule) -> dict:
    """Nội dung quy tắc, không kể mã và trạng thái bật/tắt (người dùng tắt không phải là sửa)."""
    return rule.model_dump(exclude={"id", "playbook_id", "enabled"})


def _rule_key(rule: PlaybookRule) -> tuple[str, str]:
    return rule.category, rule.rule_title


def upgrade_playbooks(repo: PlaybookRepo, old: list[Playbook], new: list[Playbook]) -> None:
    """Đưa quy tắc mặc định mới vào Playbook đã có mà không mất chỉnh sửa của người dùng.

    - Quy tắc còn y nguyên bản mặc định cũ → thay bằng bản mới, giữ trạng thái bật/tắt.
    - Quy tắc người dùng đã sửa → giữ nguyên; đã xóa → không thêm lại.
    - Quy tắc, Playbook chỉ có ở bản mới → thêm vào.
    """
    old_by_type = {pb.contract_type: pb for pb in old}
    current = {pb.contract_type: pb for pb in reversed(repo.list())}
    for pb in new:
        mine = current.get(pb.contract_type)
        before = old_by_type.get(pb.contract_type)
        if mine is None:
            if before is None:  # loại hợp đồng mới có; nếu bản cũ có mà nay thiếu là do đã xóa
                repo.create(pb)
            continue
        old_rules = {_rule_key(r): r for r in before.rules} if before else {}
        my_rules = {_rule_key(r): r for r in mine.rules}
        for rule in pb.rules:
            key = _rule_key(rule)
            was, have = old_rules.get(key), my_rules.get(key)
            if have is None:
                if was is None:
                    repo.add_rule(mine.id, rule)
            elif was is not None and _content(have) == _content(was) != _content(rule):
                repo.update_rule(
                    rule.model_copy(
                        update={
                            "id": have.id,
                            "playbook_id": have.playbook_id,
                            "enabled": have.enabled,
                        }
                    )
                )


def open_storage(data_dir: str | Path, seed: bool = True) -> Storage:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_db_engine(data_dir / DB_NAME)
    migrate(engine)
    store = Storage(data_dir=data_dir, engine=engine)
    if seed:
        if store.playbooks.count() == 0:
            for pb in load_default_playbooks():
                store.playbooks.create(pb)
        else:
            # bản trước khi có đánh số phiên bản là 1
            for v in range(int(store.settings.get(PLAYBOOKS_KEY, "1")), DEFAULT_PLAYBOOKS_VERSION):
                upgrade_playbooks(
                    store.playbooks, load_default_playbooks(v), load_default_playbooks(v + 1)
                )
        store.settings.set(PLAYBOOKS_KEY, str(DEFAULT_PLAYBOOKS_VERSION))
        # điều luật trích lục do ứng dụng cung cấp (người dùng không sửa): luôn cập nhật theo bản
        # đi kèm để bản đã đối chiếu nguồn chính thức thay bản cũ; vector tự tính lại vì text đổi
        store.laws.upsert_many(load_default_laws())
    store.sessions.mark_interrupted()
    return store
