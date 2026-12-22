"""Quản lý Playbook (F15): CRUD quy tắc, nhập/xuất JSON, khôi phục mặc định, đánh phiên bản."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from pydantic import ValidationError

from ..knowledge import LawArticle, Playbook, PlaybookRule, load_default_playbooks
from ..rules import number_patterns
from ..storage.repositories import LawRepo, PlaybookRepo

FORMAT = "contract-reviewer/playbooks@1"
CHECKS = {"number_limit", "amount_words", "cross_reference", "party_names", "keywords", "required"}


class PlaybookError(ValueError):
    pass


def validate_rule(rule: PlaybookRule) -> None:
    """Kiểm tra quy tắc RULE chạy được trước khi lưu (regex hợp lệ, đủ tham số)."""
    if rule.check_type != "RULE":
        return
    p = rule.params
    check = p.get("check")
    if check not in CHECKS:
        raise PlaybookError(f"“{rule.rule_title}”: check phải là một trong {sorted(CHECKS)}")
    try:
        if check == "number_limit":
            if not number_patterns(p):
                raise KeyError("pattern")
            for x in number_patterns(p):
                rx = re.compile(x)
                if rx.groups != 1 and set(rx.groupindex) != {"value", "unit"}:
                    raise PlaybookError(
                        f"“{rule.rule_title}”: pattern phải có đúng 1 nhóm bắt số "
                        "(hoặc hai nhóm tên value và unit)"
                    )
                if "unit" in rx.groupindex and not p.get("unit_factors"):
                    raise PlaybookError(f"“{rule.rule_title}”: có nhóm unit thì cần unit_factors")
            if p.get("max") is None and p.get("min") is None:
                raise PlaybookError(f"“{rule.rule_title}”: cần max hoặc min")
        elif check == "keywords":
            for x in [*p["patterns"], *p.get("unless_all", [])]:
                re.compile(x)
        elif check == "required" and not p["keywords"]:
            raise PlaybookError(f"“{rule.rule_title}”: keywords rỗng")
        for key in ("valid_from", "valid_until"):
            if p.get(key) is not None:
                date.fromisoformat(p[key])
    except PlaybookError:
        raise
    except KeyError as exc:
        raise PlaybookError(f"“{rule.rule_title}”: thiếu tham số {exc}") from exc
    except (TypeError, ValueError) as exc:
        raise PlaybookError(
            f"“{rule.rule_title}”: valid_from/valid_until phải là ngày dạng YYYY-MM-DD"
        ) from exc
    except re.error as exc:
        raise PlaybookError(f"“{rule.rule_title}”: biểu thức chính quy sai ({exc})") from exc


class PlaybookService:
    def __init__(self, playbooks: PlaybookRepo, laws: LawRepo):
        self.repo = playbooks
        self.law_repo = laws

    def list(self) -> list[Playbook]:
        return self.repo.list()

    def laws(self) -> list[LawArticle]:
        return self.law_repo.list()

    def set_enabled(self, rule: PlaybookRule, enabled: bool) -> PlaybookRule:
        return self.repo.update_rule(rule.model_copy(update={"enabled": enabled}))

    def update_rule(self, rule: PlaybookRule) -> PlaybookRule:
        validate_rule(rule)
        return self.repo.update_rule(rule)

    def add_rule(self, playbook_id: int, rule: PlaybookRule) -> PlaybookRule:
        validate_rule(rule)
        return self.repo.add_rule(playbook_id, rule)

    def delete_rule(self, rule_id: int) -> None:
        self.repo.delete_rule(rule_id)

    def export_json(self, path: str | Path) -> None:
        data = {
            "format": FORMAT,
            "playbooks": [
                pb.model_dump(
                    mode="json", exclude={"id": True, "rules": {"__all__": {"id", "playbook_id"}}}
                )
                for pb in self.repo.list()
            ],
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def import_json(self, path: str | Path) -> list[Playbook]:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise PlaybookError(f"Không đọc được tệp: {exc}") from exc
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise PlaybookError(f"Tệp không đúng định dạng {FORMAT}")
        try:
            playbooks = [Playbook.model_validate(p) for p in data["playbooks"]]
        except (KeyError, ValidationError) as exc:
            raise PlaybookError(f"Nội dung Playbook không hợp lệ: {exc}") from exc
        for pb in playbooks:
            for r in pb.rules:
                validate_rule(r)
        if not any(pb.contract_type == "OTHER" for pb in playbooks):
            raise PlaybookError("Cần có Playbook “Chung” (contract_type OTHER)")
        return self.repo.replace_all(playbooks)

    def reset_defaults(self) -> list[Playbook]:
        return self.repo.replace_all(load_default_playbooks())
