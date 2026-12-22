"""Gộp phát hiện từ rule engine và mô hình: bỏ trùng, đánh số, sắp theo mức rủi ro."""

from __future__ import annotations

from cr_shared.schemas import RISK_ORDER, RiskFinding

from ..knowledge import canonical_category


def _overlap(a: RiskFinding, b: RiskFinding) -> bool:
    if a.span is None or b.span is None or a.span.paragraph_id != b.span.paragraph_id:
        return False
    return a.span.start < b.span.end and b.span.start < a.span.end


class FindingMerger:
    """Nhận phát hiện theo dòng chảy (streaming). Quy tắc bỏ trùng:

    - Phát hiện của mô hình trùng vị trí và cùng nhóm với phát hiện của rule engine -> bỏ
      (luật cứng có ngưỡng chính xác, là nguồn chuẩn).
    - Hai phát hiện của mô hình trùng vị trí, cùng nhóm -> giữ cái đến trước.
    - "Cùng nhóm" so theo ``canonical_category``: Playbook gọi CROSS_REFERENCE, PROBATION_SALARY,
      LABOR_TERMINATION còn mô hình gọi REFERENCE, SALARY, TERMINATION cho cùng một rủi ro.
    - Phát hiện chưa kiểm chứng (không có Span) trùng nhóm và trùng nguyên văn trích dẫn -> bỏ.
    """

    def __init__(self) -> None:
        self.findings: list[RiskFinding] = []
        self._n = 0

    def seed(self, findings: list[RiskFinding]) -> None:
        """Nạp phát hiện đã chấp nhận ở lần chạy trước (chạy tiếp từ checkpoint): bỏ trùng với
        chúng và đánh số tiếp, không trùng mã."""
        self.findings = list(findings)
        nums = [int(f.finding_id[1:]) for f in findings if f.finding_id[1:].isdigit()]
        self._n = max(nums, default=0)

    def add(self, finding: RiskFinding) -> RiskFinding | None:
        for old in self.findings:
            if canonical_category(old.category) != canonical_category(finding.category):
                continue
            if _overlap(old, finding):
                return None
            if finding.span is None and old.exact_quote == finding.exact_quote:
                return None
        self._n += 1
        prefix = "r" if finding.source == "RULE" else "f"
        accepted = finding.model_copy(update={"finding_id": f"{prefix}{self._n:03d}"})
        self.findings.append(accepted)
        return accepted

    def add_many(self, findings: list[RiskFinding]) -> list[RiskFinding]:
        return [f for f in (self.add(x) for x in findings) if f is not None]

    def sorted(self, order_of: dict[str, int] | None = None) -> list[RiskFinding]:
        """Mức cao trước; cùng mức thì theo vị trí trong văn bản.

        ``order_of``: paragraph_id -> thứ tự.
        """
        order_of = order_of or {}

        def key(f: RiskFinding):
            pos = (order_of.get(f.span.paragraph_id, 10**9), f.span.start) if f.span else (10**9, 0)
            return (RISK_ORDER[f.risk_level], *pos)

        return sorted(self.findings, key=key)
