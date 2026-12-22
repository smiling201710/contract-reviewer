"""Sinh 3 hợp đồng mẫu (.docx) cho kiểm thử Module 3. Tên tổ chức, cá nhân đều là hư cấu.

Mỗi tệp thử một kiểu cấu trúc mà Word hay dùng:
  * hd_dich_vu.docx  – “Điều %1.” do Word tự đánh số (numPr trực tiếp), cấp con “%1.%2.”,
                       bảng lịch thanh toán, run nhiều định dạng, đoạn NFD + dấu nháy cong.
  * hd_mua_ban.docx  – tiêu đề gõ tay “ĐIỀU n:” dùng style Heading 1, danh sách a), b)
                       bắt đầu lại ở mỗi điều (startOverride), bảng có ô gộp.
  * hd_lao_dong.docx – đánh số gắn vào style riêng “Điều khoản” (style-linked numbering),
                       mục La Mã, bảng chữ ký, nhiều đoạn NFD.

Chạy:  uv run python tools/make_fixtures.py   (ghi vào tests/fixtures/contracts/)
"""

from __future__ import annotations

import datetime as dt
import sys
import unicodedata
from pathlib import Path

import docx
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "contracts"


def nfd(s: str) -> str:
    return unicodedata.normalize("NFD", s)


# ------------------------------------------------------------------ numbering helpers
def add_abstract_num(document, abstract_id: int, levels: list[tuple[str, str, int]]) -> None:
    """levels: (numFmt, lvlText, start) theo cấp 0..n."""
    numbering = document.part.numbering_part.element
    lvls = "".join(
        f'<w:lvl w:ilvl="{i}"><w:start w:val="{start}"/><w:numFmt w:val="{fmt}"/>'
        f'<w:lvlText w:val="{text}"/><w:lvlJc w:val="left"/>'
        f'<w:pPr><w:ind w:left="{360 * (i + 1)}" w:hanging="360"/></w:pPr></w:lvl>'
        for i, (fmt, text, start) in enumerate(levels)
    )
    an = parse_xml(
        f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{abstract_id}">'
        f'<w:multiLevelType w:val="multilevel"/>{lvls}</w:abstractNum>'
    )
    existing = numbering.findall(qn("w:abstractNum"))
    if existing:
        existing[-1].addnext(an)
    else:
        numbering.insert(0, an)


def add_num(
    document, num_id: int, abstract_id: int, start_override: dict[int, int] | None = None
) -> None:
    overrides = "".join(
        f'<w:lvlOverride w:ilvl="{lvl}"><w:startOverride w:val="{v}"/></w:lvlOverride>'
        for lvl, v in (start_override or {}).items()
    )
    document.part.numbering_part.element.append(
        parse_xml(
            f'<w:num {nsdecls("w")} w:numId="{num_id}"><w:abstractNumId w:val="{abstract_id}"/>'
            f"{overrides}</w:num>"
        )
    )


def set_numpr(paragraph, num_id: int, ilvl: int = 0) -> None:
    ppr = paragraph._p.get_or_add_pPr()
    ppr.append(
        parse_xml(
            f'<w:numPr {nsdecls("w")}><w:ilvl w:val="{ilvl}"/><w:numId w:val="{num_id}"/></w:numPr>'
        )
    )


def numbered(document, text: str, num_id: int, ilvl: int = 0, bold: bool = False):
    p = document.add_paragraph()
    set_numpr(p, num_id, ilvl)
    run = p.add_run(text)
    run.bold = bold
    return p


def fixed_props(document, title: str) -> None:
    cp = document.core_properties
    cp.title = title
    cp.author = "Contract Reviewer – dữ liệu mẫu"
    cp.created = cp.modified = dt.datetime(2026, 12, 1, 8, 0, 0)


def header_block(document, title: str, number: str) -> None:
    for text, bold in [
        ("CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", True),
        ("Độc lập – Tự do – Hạnh phúc", False),
        (title, True),
        (f"Số: {number}", False),
    ]:
        p = document.add_paragraph()
        p.alignment = 1
        p.add_run(text).bold = bold


# ------------------------------------------------------------------ hợp đồng 1
def make_dich_vu(path: Path) -> None:
    d = docx.Document()
    fixed_props(d, "Hợp đồng cung cấp dịch vụ (mẫu)")
    add_abstract_num(d, 90, [("decimal", "Điều %1.", 1), ("decimal", "%1.%2.", 1)])
    add_num(d, 90, 90)

    header_block(d, "HỢP ĐỒNG CUNG CẤP DỊCH VỤ", "15/2026/HĐDV")
    d.add_paragraph("Căn cứ Bộ luật Dân sự số 91/2015/QH13;")
    d.add_paragraph("Căn cứ Luật Thương mại số 36/2005/QH11;")
    d.add_paragraph("Hôm nay, ngày 01 tháng 12 năm 2026, tại Hà Nội, chúng tôi gồm:")
    d.add_paragraph("BÊN A (Bên thuê dịch vụ): CÔNG TY TNHH THƯƠNG MẠI HOA SEN XANH")
    d.add_paragraph("Mã số thuế: 0100000001\tĐại diện: Ông Trần Văn Mẫu – Giám đốc")
    d.add_paragraph("BÊN B (Bên cung cấp dịch vụ): CÔNG TY CỔ PHẦN GIẢI PHÁP SAO MAI")
    d.add_paragraph("Mã số thuế: 0100000002\tĐại diện: Bà Lê Thị Ví Dụ – Tổng Giám đốc")

    numbered(d, "Đối tượng hợp đồng", 90, 0, bold=True)
    numbered(d, "Bên B cung cấp cho Bên A dịch vụ bảo trì hệ thống máy chủ theo Phụ lục 01.", 90, 1)
    numbered(d, "Phạm vi dịch vụ có thể được điều chỉnh bằng văn bản do hai bên ký.", 90, 1)

    numbered(d, "Giá trị hợp đồng", 90, 0, bold=True)
    numbered(d, "Tổng giá trị hợp đồng là 1.200.000.000 đồng (Một tỷ hai trăm triệu đồng).", 90, 1)

    numbered(d, "Thanh toán", 90, 0, bold=True)
    p = numbered(d, "Bên A thanh toán cho Bên B ", 90, 1)
    p.add_run("trong vòng 60 ngày").bold = True
    p.add_run(" kể từ ngày nhận được hóa đơn hợp lệ.")
    d.add_paragraph("Lịch thanh toán:")
    t = d.add_table(rows=3, cols=3)
    t.style = "Table Grid"
    for r, row in enumerate(
        [
            ("Đợt", "Tỷ lệ", "Thời hạn"),
            ("Đợt 1", "30%", "Sau khi ký hợp đồng"),
            ("Đợt 2", "70%", "Sau khi nghiệm thu, trong vòng 60 ngày"),
        ]
    ):
        for c, val in enumerate(row):
            t.cell(r, c).text = val

    numbered(d, "Thời hạn hợp đồng", 90, 0, bold=True)
    numbered(
        d,
        "Hợp đồng có hiệu lực 12 tháng kể từ ngày ký và được tự động gia hạn thêm "
        "12 tháng nếu không bên nào có ý kiến.",
        90,
        1,
    )

    numbered(d, "Phạt vi phạm", 90, 0, bold=True)
    p = numbered(d, "Bên vi phạm nghĩa vụ phải chịu ", 90, 1)
    r = p.add_run("phạt 15% giá trị phần nghĩa vụ bị vi phạm")
    r.italic = True
    r.font.size = Pt(12)
    p.add_run(".")
    d.add_paragraph("Điều 5 của hợp đồng này không loại trừ quyền yêu cầu bồi thường thiệt hại.")

    numbered(d, "Trách nhiệm bồi thường", 90, 0, bold=True)
    numbered(
        d,
        nfd(
            "Bên B không chịu trách nhiệm đối với bất kỳ thiệt hại gián tiếp nào phát sinh "
            "từ việc sử dụng dịch vụ."
        ),
        90,
        1,
    )

    numbered(d, "Chấm dứt hợp đồng", 90, 0, bold=True)
    numbered(d, "Bên B có quyền đơn phương chấm dứt hợp đồng mà không cần báo trước.", 90, 1)

    numbered(d, "Bảo mật", 90, 0, bold=True)
    numbered(d, "Các bên giữ bí mật “thông tin mật” trong thời hạn 01 năm sau khi chấm dứt.", 90, 1)

    numbered(d, "Điều khoản chung", 90, 0, bold=True)
    numbered(d, "Hợp đồng được lập thành 02 bản có giá trị pháp lý như nhau.", 90, 1)
    d.save(path)


# ------------------------------------------------------------------ hợp đồng 2
def make_mua_ban(path: Path) -> None:
    d = docx.Document()
    fixed_props(d, "Hợp đồng mua bán hàng hóa (mẫu)")
    add_abstract_num(d, 91, [("lowerLetter", "%1)", 1)])

    header_block(d, "HỢP ĐỒNG MUA BÁN HÀNG HÓA", "08/2026/HĐMB")
    d.add_paragraph("Bên bán (Bên A): CÔNG TY TNHH VẬT TƯ PHƯƠNG NAM (hư cấu)")
    d.add_paragraph("Bên mua (Bên B): CÔNG TY TNHH XÂY DỰNG BẮC HÀ (hư cấu)")

    def heading(text: str):
        d.add_paragraph(text, style="Heading 1")

    def letter_list(num_id: int, items: list[str]):
        add_num(d, num_id, 91, start_override={0: 1})
        for it in items:
            numbered(d, it, num_id, 0)

    heading("ĐIỀU 1: HÀNG HÓA, SỐ LƯỢNG, GIÁ")
    t = d.add_table(rows=4, cols=4)
    t.style = "Table Grid"
    merged = t.cell(0, 0).merge(t.cell(0, 3))
    merged.text = "BẢNG KÊ HÀNG HÓA"
    for r, row in enumerate(
        [
            ("Tên hàng", "Đơn vị", "Số lượng", "Đơn giá (đồng)"),
            ("Thép cuộn D10", "tấn", "50", "15.000.000"),
            ("Xi măng PCB40", "tấn", "200", "1.500.000"),
        ],
        start=1,
    ):
        for c, val in enumerate(row):
            t.cell(r, c).text = val
    d.add_paragraph(
        "1.1. Tổng giá trị: 1.050.000.000 đồng (Một tỷ không trăm năm mươi triệu đồng)."
    )

    heading("ĐIỀU 2: CHẤT LƯỢNG HÀNG HÓA")
    letter_list(
        101, ["Hàng mới 100%, đúng tiêu chuẩn TCVN.", "Có chứng nhận xuất xứ và chất lượng."]
    )

    heading("ĐIỀU 3: GIAO HÀNG")
    letter_list(
        102,
        [
            "Thời gian giao hàng: trong vòng 15 ngày kể từ ngày ký.",
            "Địa điểm giao hàng: công trường của Bên B.",
        ],
    )

    heading("ĐIỀU 4: THANH TOÁN")
    d.add_paragraph(nfd("4.1. Bên B thanh toán 100% giá trị trong vòng 90 ngày sau khi nhận hàng."))
    d.add_paragraph("4.2. Chậm thanh toán chịu lãi 0,05%/ngày trên số tiền chậm trả.")

    heading("ĐIỀU 5: PHẠT VI PHẠM")
    d.add_paragraph("Bên vi phạm chịu phạt 12% giá trị hợp đồng.")

    heading("ĐIỀU 6: BẤT KHẢ KHÁNG")
    letter_list(
        103, ["Thiên tai, hỏa hoạn, dịch bệnh.", "Quyết định của cơ quan nhà nước có thẩm quyền."]
    )

    heading("ĐIỀU 7: GIẢI QUYẾT TRANH CHẤP")
    d.add_paragraph(
        "Tranh chấp được giải quyết tại Tòa án nhân dân có thẩm quyền nơi Bên A đặt trụ sở."
    )
    d.save(path)


# ------------------------------------------------------------------ hợp đồng 3
def make_lao_dong(path: Path) -> None:
    d = docx.Document()
    fixed_props(d, "Hợp đồng lao động (mẫu)")
    add_abstract_num(d, 92, [("decimal", "Điều %1.", 1), ("lowerLetter", "%2)", 1)])
    add_num(d, 92, 92)
    add_abstract_num(d, 93, [("upperRoman", "%1.", 1)])
    add_num(d, 93, 93)

    style = d.styles.add_style("Dieu khoan", WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = d.styles["Normal"]
    style.font.bold = True
    style.element.get_or_add_pPr().append(
        parse_xml(f'<w:numPr {nsdecls("w")}><w:ilvl w:val="0"/><w:numId w:val="92"/></w:numPr>')
    )
    sub = d.styles.add_style("Muc nho", WD_STYLE_TYPE.PARAGRAPH)
    sub.base_style = d.styles["Normal"]
    sub.element.get_or_add_pPr().append(
        parse_xml(f'<w:numPr {nsdecls("w")}><w:ilvl w:val="1"/><w:numId w:val="92"/></w:numPr>')
    )

    header_block(d, "HỢP ĐỒNG LAO ĐỘNG", "27/2026/HĐLĐ")
    numbered(d, "THÔNG TIN CÁC BÊN", 93, 0, bold=True)
    d.add_paragraph("Người sử dụng lao động: CÔNG TY TNHH PHẦN MỀM ÁNH DƯƠNG (hư cấu)")
    d.add_paragraph(nfd("Người lao động: Nguyễn Văn Thử, sinh ngày 01/01/2000"))
    numbered(d, "NỘI DUNG HỢP ĐỒNG", 93, 0, bold=True)

    def dieu(title: str, items: list[str]):
        d.add_paragraph(title, style="Dieu khoan")
        for it in items:
            d.add_paragraph(it, style="Muc nho")

    dieu(
        "Thời hạn và công việc",
        [
            "Loại hợp đồng: xác định thời hạn 24 tháng.",
            "Công việc: lập trình viên.",
        ],
    )
    dieu(
        "Thử việc",
        [
            nfd("Thời gian thử việc: 90 ngày."),
            "Tiền lương thử việc bằng 70% mức lương chính thức.",
        ],
    )
    dieu(
        "Tiền lương",
        [
            "Mức lương: 20.000.000 đồng/tháng.",
            "Trả lương vào ngày 10 hằng tháng.",
        ],
    )
    dieu("Thời giờ làm việc", ["Làm việc 48 giờ/tuần, từ thứ Hai đến thứ Bảy."])
    dieu(
        "Chấm dứt hợp đồng",
        [
            nfd(
                "Người sử dụng lao động có quyền đơn phương chấm dứt hợp đồng khi người lao động "
                "nghỉ việc quá 05 ngày."
            ),
        ],
    )
    dieu("Điều khoản thi hành", ["Hợp đồng lập thành 02 bản, mỗi bên giữ 01 bản."])

    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "NGƯỜI LAO ĐỘNG"
    t.cell(0, 1).text = "NGƯỜI SỬ DỤNG LAO ĐỘNG"
    t.cell(1, 0).text = "(Ký, ghi rõ họ tên)"
    t.cell(1, 1).text = "(Ký tên, đóng dấu)"
    d.save(path)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    make_dich_vu(OUT / "hd_dich_vu.docx")
    make_mua_ban(OUT / "hd_mua_ban.docx")
    make_lao_dong(OUT / "hd_lao_dong.docx")
    for f in sorted(OUT.glob("*.docx")):
        print("đã ghi", f.relative_to(OUT.parent.parent.parent))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    main()
