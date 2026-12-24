"""Rule engine: kiểm bằng code những gì code làm được (con số, ngày, số tiền, tham chiếu chéo).

Nguyên tắc 5 của kế hoạch: code thuần làm được thì không dùng LLM. Mọi ngưỡng nằm trong
``PlaybookRule.params`` (bảng playbook_rules.params_json), không viết cứng ở đây.

Các loại kiểm tra (``params["check"]``):

- ``number_limit``: ``pattern`` hoặc ``patterns`` (nhiều cách viết của cùng một ngưỡng); mỗi regex
  có đúng 1 nhóm bắt số, hoặc nhóm tên ``value`` kèm nhóm tên ``unit``. Có ``unit`` thì nhân hệ số
  trong ``unit_factors`` trước khi so (vd {"ngày": 1, "tháng": 30}). Báo khi số > ``max`` hoặc
  < ``min``. Tùy chọn ``scope`` (đoạn hoặc tiêu đề điều khoản phải chứa từ này).

Mọi loại kiểm tra nhận thêm ``valid_from`` / ``valid_until`` (ISO, vd "2027-12-31"): chỉ áp dụng
cho hợp đồng giao kết trong khoảng đó (ngày giao kết lấy từ ``ContractMeta.signed_on``, không
có thì là hôm nay). Dùng khi căn cứ pháp lý của ngưỡng bị sửa hoặc bãi bỏ, vd mức phạt 8% của
Điều 301 Luật Thương mại hết áp dụng với hợp đồng giao kết từ 01/01/2028 (Luật 27/2026/QH16).
- ``amount_words``: số tiền bằng số khác số tiền bằng chữ trong ngoặc.
- ``cross_reference``: "Điều n" được nhắc tới nhưng hợp đồng không có Điều n.
- ``party_names``: tên công ty nhắc trong thân hợp đồng không khớp tên các bên ở phần mở đầu.
- ``keywords``: có một trong các mẫu câu rủi ro (``patterns``). Đoạn khớp ĐỦ mọi mẫu trong
  ``unless_all`` thì bỏ qua (vd quyền chấm dứt dành cho cả hai bên và có báo trước).
- ``required``: hợp đồng phải có điều khoản chứa một trong ``keywords``;
  thiếu thì báo MissingClause.

Mọi loại kiểm tra cũng nhận ``commercial_only`` (chỉ hợp đồng thương mại) và ``exclude_types``
(danh sách loại hợp đồng không áp dụng, vd quy tắc Chung không đúng với hợp đồng lao động).
``prompt_context: false``: code đã kiểm đủ, không đưa quy tắc vào ngữ cảnh của mô hình.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date

from cr_shared.schemas import ClauseItem, ContractMeta, MissingClause, Paragraph, RiskFinding, Span
from rapidfuzz import fuzz

from ..knowledge import PlaybookRule, law_date
from .ai_instructions import find_ai_instructions
from .vn_numbers import NumberWordsError, parse_vn_number, words_to_number

_ARTICLE_TITLE = re.compile(r"^(?:Điều|ĐIỀU|Article|ARTICLE)\s+(\d+)\b")
_ARTICLE_MENTION = re.compile(r"\b(?:Điều|điều)\s+(\d+)\b")
_LAW_AFTER = re.compile(
    r"^[^.;\n]{0,40}?\b(?:Luật|luật|Bộ luật|Nghị định|Thông tư|Pháp lệnh|Hiến pháp|BLDS|LTM|BLLĐ)\b"
)
_AMOUNT = re.compile(
    r"(\d{1,3}(?:\.\d{3})+|\d+)\s*(?:đồng|VNĐ|VND)\s*\(\s*(?:[Bb]ằng chữ\s*:\s*)?([^)]+?)\s*\)"
)
_PARTY_DEF = re.compile(
    r"^(?:BÊN\s+[AB]|Bên\s+[AB]|Bên\s+(?:bán|mua|thuê|cho thuê)|Người sử dụng lao động"
    # mẫu của cơ quan nhà nước ghi tên ở dòng riêng dưới “BÊN A: …”
    r"|Tên\s+(?:doanh nghiệp|công ty|đơn vị))"
    r"[^:]{0,60}:\s*(.+)$",
    re.IGNORECASE,
)
_LEGAL_FORM = (
    r"(?:công ty|cty)\s+(?:(?:tnhh|trách nhiệm hữu hạn|cổ phần|cp)\s+)?"
    r"(?:(?:một thành viên|mtv|hai thành viên trở lên)\s+)?"
)
_LEGAL_PREFIX = re.compile(r"^\s*" + _LEGAL_FORM, re.IGNORECASE)
# tên công ty: loại hình + tối đa 60 ký tự, dừng ở dấu câu hoặc trước "công ty" kế tiếp
_COMPANY = re.compile(r"\b" + _LEGAL_FORM + r"(?:(?!công ty|cty)[^,.;:()\n]){2,60}", re.IGNORECASE)


def _name_core(name: str) -> str:
    """Phần tên riêng: bỏ loại hình doanh nghiệp, chữ hoa, gộp khoảng trắng."""
    return " ".join(_LEGAL_PREFIX.sub("", name).upper().split())


@dataclass
class RuleResult:
    findings: list[RiskFinding] = field(default_factory=list)
    missing: list[MissingClause] = field(default_factory=list)


class _Ctx:
    def __init__(self, paragraphs: list[Paragraph], clauses: list[ClauseItem], meta: ContractMeta):
        self.paragraphs = paragraphs
        self.clauses = clauses
        self.meta = meta
        self.clause_of: dict[str, ClauseItem] = {}
        for c in clauses:
            for pid in c.paragraph_ids:
                self.clause_of.setdefault(pid, c)

    def body(self) -> Iterable[tuple[Paragraph, ClauseItem]]:
        for p in self.paragraphs:
            c = self.clause_of.get(p.paragraph_id)
            if c is not None:
                yield p, c


def number_patterns(params: dict) -> list[str]:
    """Các cách viết của một ``number_limit``: ``pattern`` rồi tới ``patterns``."""
    single = [params["pattern"]] if params.get("pattern") else []
    return single + list(params.get("patterns") or [])


def _word_end(text: str, end: int) -> int:
    """Không cắt giữa một từ: lùi về khoảng trắng gần nhất nếu ``end`` rơi vào giữa từ."""
    if end < len(text) and text[end].isalnum() and end > 0 and text[end - 1].isalnum():
        cut = text.rfind(" ", 0, end)
        if cut > 0:
            return cut
    return end


class RuleEngine:
    def __init__(self, rules: Iterable[PlaybookRule], today: date | None = None):
        self.rules = [r for r in rules if r.enabled and r.check_type == "RULE"]
        self.today = today  # để kiểm thử; None = ngày hiện tại

    @staticmethod
    def applies_on(rule: PlaybookRule, day: date) -> bool:
        lo, hi = rule.params.get("valid_from"), rule.params.get("valid_until")
        if lo and day < date.fromisoformat(lo):
            return False
        return not (hi and day > date.fromisoformat(hi))

    def run(
        self, paragraphs: list[Paragraph], clauses: list[ClauseItem], meta: ContractMeta
    ) -> RuleResult:
        ctx = _Ctx(paragraphs, clauses, meta)
        out = RuleResult()
        day = law_date(meta, self.today)
        for rule in self.rules:
            check = rule.params.get("check")
            handler = getattr(self, f"_check_{check}", None)
            if handler is None:
                raise ValueError(f"Quy tắc {rule.id} có check không hợp lệ: {check!r}")
            if rule.params.get("commercial_only") and not meta.is_commercial:
                continue
            if meta.contract_type in rule.params.get("exclude_types", ()):
                continue
            if not self.applies_on(rule, day):
                continue
            handler(rule, ctx, out)
        out.findings += find_ai_instructions(ctx.body())
        for i, f in enumerate(out.findings, start=1):
            out.findings[i - 1] = f.model_copy(update={"finding_id": f"r{i:03d}"})
        return out

    # ------------------------------------------------------------------ tiện ích
    @staticmethod
    def _finding(
        rule: PlaybookRule,
        p: Paragraph,
        c: ClauseItem,
        start: int,
        end: int,
        explanation: str,
        level: str | None = None,
    ) -> RiskFinding:
        while end > start and p.text[end - 1] in " ,":
            end -= 1
        return RiskFinding(
            finding_id="r000",
            clause_id=c.clause_id,
            source="RULE",
            risk_level=level or rule.severity_default,
            category=rule.category,
            rule_id=rule.id,
            exact_quote=p.text[start:end],
            span=Span(paragraph_id=p.paragraph_id, start=start, end=end),
            match_score=100.0,
            explanation=explanation,
            legal_basis=rule.legal_basis,
            suggested_text=rule.fallback_position or rule.standard_position,
        )

    # ------------------------------------------------------------------ các loại kiểm tra
    def _check_number_limit(self, rule: PlaybookRule, ctx: _Ctx, out: RuleResult) -> None:
        patterns = [re.compile(x, re.IGNORECASE) for x in number_patterns(rule.params)]
        factors = {k.lower(): v for k, v in rule.params.get("unit_factors", {}).items()}
        scope = rule.params.get("scope")
        hi, lo = rule.params.get("max"), rule.params.get("min")
        unit = rule.params.get("unit", "")
        for p, c in ctx.body():
            if scope and scope.lower() not in (p.text + " " + c.title).lower():
                continue
            seen: list[tuple[int, int]] = []  # cách viết trước đã xét số này
            for m in (m for pattern in patterns for m in pattern.finditer(p.text)):
                group = "value" if "value" in m.re.groupindex else 1
                number = m.span(group)
                if number in seen:
                    continue
                seen.append(number)
                value = parse_vn_number(m.group(group))
                shown = f"{m.group(group)}{unit}"
                found_unit = m.groupdict().get("unit")
                if found_unit:
                    factor = factors.get(found_unit.lower(), 1)
                    value *= factor
                    shown = f"{m.group(group)} {found_unit}"
                    if factor != 1:
                        shown += f" (khoảng {value:g}{unit})"
                if hi is not None and value > hi:
                    why = f"Giá trị {shown} vượt mức tối đa {hi}{unit}."
                elif lo is not None and value < lo:
                    why = f"Giá trị {shown} thấp hơn mức tối thiểu {lo}{unit}."
                else:
                    continue
                end = _word_end(p.text, m.end())
                out.findings.append(
                    self._finding(rule, p, c, m.start(), end, f"{rule.rule_title}: {why}")
                )

    def _check_amount_words(self, rule: PlaybookRule, ctx: _Ctx, out: RuleResult) -> None:
        for p, c in ctx.body():
            for m in _AMOUNT.finditer(p.text):
                digits = int(parse_vn_number(m.group(1)))
                try:
                    words = words_to_number(m.group(2))
                except NumberWordsError:
                    continue  # trong ngoặc không phải số tiền bằng chữ
                if words != digits:
                    why = (
                        f"Số tiền bằng số ({digits:,} đồng) khác bằng chữ ({words:,} đồng)."
                    ).replace(",", ".")
                    out.findings.append(self._finding(rule, p, c, m.start(), m.end(), why))

    def _check_cross_reference(self, rule: PlaybookRule, ctx: _Ctx, out: RuleResult) -> None:
        articles = {int(m.group(1)) for c in ctx.clauses if (m := _ARTICLE_TITLE.match(c.title))}
        if not articles:
            return
        headings = {c.paragraph_ids[0] for c in ctx.clauses}
        for p, c in ctx.body():
            for m in _ARTICLE_MENTION.finditer(p.text):
                if p.paragraph_id in headings and m.start() == 0:
                    continue  # chính tiêu đề điều khoản
                if _LAW_AFTER.match(p.text[m.end() :]):
                    continue  # "Điều 301 Luật Thương mại" là điều luật, không phải điều khoản
                n = int(m.group(1))
                if n not in articles:
                    why = (
                        f"Tham chiếu tới Điều {n} nhưng hợp đồng chỉ có "
                        f"Điều {min(articles)}–{max(articles)}."
                    )
                    out.findings.append(self._finding(rule, p, c, m.start(), m.end(), why))

    def _check_party_names(self, rule: PlaybookRule, ctx: _Ctx, out: RuleResult) -> None:
        preamble = next((c for c in ctx.clauses if c.clause_id == "c00"), None)
        if preamble is None:
            return
        by_id = {p.paragraph_id: p for p in ctx.paragraphs}
        cores = []
        for pid in preamble.paragraph_ids:
            m = _PARTY_DEF.match(by_id[pid].text)
            if m and _LEGAL_PREFIX.match(m.group(1)):
                cores.append(_name_core(re.sub(r"\(hư cấu\)", "", m.group(1))))
        if not cores:
            return
        threshold = rule.params.get("min_similarity", 85)
        for p, c in ctx.body():
            if c.clause_id == "c00":
                continue
            for m in _COMPANY.finditer(p.text):
                core = _name_core(m.group(0))
                # chỉ so phần đầu (sau tên có thể là phần còn lại của câu)
                score = max(fuzz.ratio(core[: len(n)], n) for n in cores)
                if score >= threshold:
                    continue
                # tên riêng: các từ viết hoa chữ đầu liền nhau sau loại hình doanh nghiệp
                name_start = m.start() + _LEGAL_PREFIX.match(m.group(0)).end()
                end = name_start
                for w in re.finditer(r"\S+", p.text[name_start : m.end()]):
                    if not (w.group(0)[0].isupper() or w.group(0)[0].isdigit()):
                        break
                    end = name_start + w.end()
                if end == name_start:
                    continue
                quote = p.text[m.start() : end]
                why = f"“{quote}” không khớp tên bên nào ở phần mở đầu."
                out.findings.append(self._finding(rule, p, c, m.start(), end, why))

    def _check_keywords(self, rule: PlaybookRule, ctx: _Ctx, out: RuleResult) -> None:
        patterns = [re.compile(x, re.IGNORECASE) for x in rule.params["patterns"]]
        unless = [re.compile(x, re.IGNORECASE) for x in rule.params.get("unless_all", [])]
        for p, c in ctx.body():
            if unless and all(x.search(p.text) for x in unless):
                continue
            seen: list[tuple[int, int]] = []
            for pat in patterns:
                for m in pat.finditer(p.text):
                    end = _word_end(p.text, m.end())
                    if any(s < end and m.start() < e for s, e in seen):
                        continue  # mẫu khác đã báo đúng chỗ này
                    seen.append((m.start(), end))
                    out.findings.append(
                        self._finding(rule, p, c, m.start(), end, rule.standard_position)
                    )

    def _check_required(self, rule: PlaybookRule, ctx: _Ctx, out: RuleResult) -> None:
        keywords = [k.lower() for k in rule.params["keywords"]]
        for c in ctx.clauses:
            text = (c.title + "\n" + c.text).lower()
            if any(k in text for k in keywords):
                return
        out.missing.append(
            MissingClause(
                category=rule.category,
                reason=f"Không thấy điều khoản về {rule.rule_title.lower()}.",
                risk_level=rule.severity_default,
                template_text=rule.standard_position,
            )
        )
