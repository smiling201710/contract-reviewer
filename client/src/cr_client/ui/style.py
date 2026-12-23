"""Màu theo mức rủi ro, dùng chung cho thẻ rủi ro và highlight trên văn bản."""

from PySide6.QtGui import QColor

RISK_TEXT = {"HIGH": "Cao", "MEDIUM": "Trung bình", "LOW": "Thấp"}
# (nền nhạt khi hiển thị tất cả, nền đậm khi đang chọn, màu nhấn cho viền/nhãn)
RISK_COLORS = {
    "HIGH": ("#FDE2E1", "#F5A3A0", "#C62828"),
    "MEDIUM": ("#FFF1CC", "#FFD166", "#A15C00"),
    "LOW": ("#DDEFFB", "#9CCFF2", "#1565C0"),
}
ACTION_TEXT = {
    "PENDING": "Chờ duyệt",
    "ACCEPTED": "Đã chấp nhận",
    "EDITED": "Đã sửa",
    "IGNORED": "Đã bỏ qua",
}
ACTION_COLORS = {
    "PENDING": "#5F6368",
    "ACCEPTED": "#1B7F4B",
    "EDITED": "#1565C0",
    "IGNORED": "#5F6368",
}
TOOL_TEXT = {
    "search_clauses": "tìm điều khoản",
    "get_clause": "đọc điều khoản",
    "list_findings": "xem rủi ro",
    "lookup_playbook": "tra Playbook",
    "lookup_law": "tra điều luật",
    "reaudit_clause": "rà soát lại",
    "ask_user": "hỏi lại bạn",
}


def faint(level: str) -> QColor:
    return QColor(RISK_COLORS[level][0])


def strong(level: str) -> QColor:
    return QColor(RISK_COLORS[level][1])


def accent(level: str) -> str:
    return RISK_COLORS[level][2]


CATEGORY_TEXT = {
    "PENALTY": "Phạt vi phạm",
    "PAYMENT": "Thanh toán",
    "LATE_PAYMENT": "Lãi chậm thanh toán",
    "AUTO_RENEWAL": "Gia hạn tự động",
    "TERMINATION": "Chấm dứt hợp đồng",
    "LIABILITY": "Trách nhiệm bồi thường",
    "CONFIDENTIALITY": "Bảo mật",
    "AMOUNT_WORDS": "Số tiền bằng chữ",
    "CROSS_REFERENCE": "Tham chiếu điều khoản",
    "PARTY_NAME": "Tên các bên",
    "FORCE_MAJEURE": "Bất khả kháng",
    "DISPUTE": "Giải quyết tranh chấp",
    "WARRANTY": "Bảo hành",
    "ACCEPTANCE": "Nghiệm thu",
    "DELIVERY": "Giao hàng",
    "PROBATION": "Thử việc",
    "PROBATION_SALARY": "Lương thử việc",
    "WORKING_HOURS": "Thời giờ làm việc",
    "SOCIAL_INSURANCE": "Bảo hiểm xã hội",
    "LABOR_TERMINATION": "Chấm dứt HĐLĐ",
    "WAIVER": "Từ bỏ quyền",
    # tên nhóm mô hình trả về (prompt CATEGORIES) mà Playbook đặt tên khác
    "REFERENCE": "Tham chiếu điều khoản",
    "SALARY": "Tiền lương",
    "INTELLECTUAL_PROPERTY": "Sở hữu trí tuệ",
    "CONFIDENTIALITY_SCOPE": "Phạm vi thông tin mật",
    "CONFIDENTIALITY_EXCEPTION": "Ngoại lệ bảo mật",
    "CONFIDENTIALITY_RETURN": "Hoàn trả, tiêu hủy tài liệu",
    "BREACH_REMEDY": "Xử lý vi phạm",
    "AI_INSTRUCTION": "Câu ra lệnh cho AI",
    "OTHER": "Khác",
}
SOURCE_TEXT = {"RULE": "Quy tắc cố định", "LLM": "AI đánh giá"}
CONTRACT_TYPE_TEXT = {
    "SERVICE": "Dịch vụ",
    "SALE": "Mua bán hàng hóa",
    "LABOR": "Lao động",
    "NDA": "Bảo mật (NDA)",
    "OTHER": "Khác",
}
STATUS_TEXT = {
    "RUNNING": "Đang chạy",
    "COMPLETED": "Hoàn tất",
    "CANCELLED": "Đã hủy",
    "FAILED": "Lỗi",
}
