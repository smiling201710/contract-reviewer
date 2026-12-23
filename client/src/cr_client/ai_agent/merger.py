"""Gộp phát hiện từ rule engine và mô hình: bỏ trùng, đánh số, sắp theo mức rủi ro."""

from __future__ import annotations

from cr_shared.schemas import RISK_ORDER, RiskFinding

from ..knowledge import canonical_category


def _overlap(a: RiskFinding, b: RiskFinding) -> bool:
    if a.span is None or b.span is None or a.span.paragraph_id != b.span.paragraph_id:
        return False
    return a.span.start < b.span.end and b.span.start < a.span.end


def _merge(old: RiskFinding, new: RiskFinding) -> RiskFinding:
    level = min(old.risk_level, new.risk_level, key=RISK_ORDER.__getitem__)
    basis = old.legal_basis
    for part in (x.strip() for x in (new.legal_basis or "").split(";")):
        # "Điều 301 Luật Thương mại 2005" đã nằm trong căn cứ dài hơn thì không lặp lại
        if part and part.lower() not in (basis or "").lower():
            basis = f"{basis}; {part}" if basis else part
    return old.model_copy(update={"risk_level": level, "legal_basis": basis})


def upsert_findings(old: list[RiskFinding], new: list[RiskFinding]) -> list[RiskFinding]:
    """Nối danh sách; mã đã có thì thay tại chỗ, giữ lựa chọn của người dùng ở bản cũ."""
    out = list(old)
    at = {f.finding_id: i for i, f in enumerate(out)}
    for f in new:
        i = at.get(f.finding_id)
        if i is None:
            at[f.finding_id] = len(out)
            out.append(f)
        else:
            keep = {"user_action": out[i].user_action, "final_text": out[i].final_text}
            out[i] = f.model_copy(update=keep)
    return out


class FindingMerger:
    """Nhận phát hiện theo dòng chảy (streaming). Quy tắc gộp trùng:

    - Cùng điều khoản, cùng nhóm và trích dẫn trùng hoặc chồng nhau -> một phát hiện: giữ bản đến
      trước (luật cứng luôn chạy trước mô hình, có ngưỡng chính xác), lấy mức rủi ro cao nhất và
      mọi căn cứ pháp lý của các bản.
    - Khác nhóm, hoặc cùng nhóm nhưng khác chỗ trong văn bản -> hai rủi ro riêng.
    - "Cùng nhóm" so theo ``canonical_category``: Playbook gọi CROSS_REFERENCE, PROBATION_SALARY,
      LABOR_TERMINATION còn mô hình gọi REFERENCE, SALARY, TERMINATION cho cùng một rủi ro.
    - Phát hiện chưa kiểm chứng (không có Span) trùng nhóm và trùng nguyên văn trích dẫn -> gộp.

    Bản đã phát đi mà thay đổi khi gộp thì được trả lại với đúng ``finding_id`` cũ: nơi nhận
    (giao diện, cơ sở dữ liệu, trạng thái đồ thị) cập nhật theo mã thay vì thêm mới.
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
        """Phát hiện mới, hoặc bản cũ vừa đổi vì gộp thêm; None nếu trùng và không có gì mới."""
        for i, old in enumerate(self.findings):
            if canonical_category(old.category) != canonical_category(finding.category):
                continue
            if _overlap(old, finding) or (
                finding.span is None and old.exact_quote == finding.exact_quote
            ):
                merged = _merge(old, finding)
                if merged == old:
                    return None
                self.findings[i] = merged
                return merged
        self._n += 1
        prefix = "r" if finding.source == "RULE" else "f"
        accepted = finding.model_copy(update={"finding_id": f"{prefix}{self._n:03d}"})
        self.findings.append(accepted)
        return accepted

    def add_many(self, findings: list[RiskFinding]) -> list[RiskFinding]:
        """Các phát hiện mới hoặc vừa đổi, mỗi mã một lần (bản cuối cùng)."""
        changed = {f.finding_id: f for f in (self.add(x) for x in findings) if f is not None}
        return list(changed.values())

    def sorted(self, order_of: dict[str, int] | None = None) -> list[RiskFinding]:
        """Mức cao trước; cùng mức thì theo vị trí trong văn bản.

        ``order_of``: paragraph_id -> thứ tự.
        """
        order_of = order_of or {}

        def key(f: RiskFinding):
            pos = (order_of.get(f.span.paragraph_id, 10**9), f.span.start) if f.span else (10**9, 0)
            return (RISK_ORDER[f.risk_level], *pos)

        return sorted(self.findings, key=key)
