"""Sinh ``client/src/cr_client/assets/law_full.json``: toàn văn bốn luật ứng dụng dùng.

Nguồn (chỉ trang chính thức, xem ``SOURCES``):

* Bộ luật Dân sự: Cơ sở dữ liệu quốc gia về VBPL (Bộ Tư pháp); đối chiếu bản PDF Công báo.
* Luật Thương mại, Bộ luật Lao động, Luật Sở hữu trí tuệ: văn bản hợp nhất trên Công báo điện tử
  (.docx). Chú thích sửa đổi trong .docx là footnote thật nên tách được khỏi lời văn, không phải
  đoán như khi trích từ PDF.

Mỗi điều của văn bản hợp nhất được so từng chữ cái và chữ số với bản gốc ở CSDL quốc gia, theo
từng khoản. Khoản nào khác mà không có footnote sửa đổi thì script dừng, trừ những chỗ đã đọc và
ghi trong ``SPELLING`` (khác chính tả) hoặc ``FIXES`` (nguồn gõ sai).

Cách dùng::

    uv run python tools/build_law_full.py --sources DIR --download   # tải nguồn còn thiếu vào DIR
    # ltm.doc là Word 97: chuyển bằng tools/word_resave.ps1 -Path DIR/ltm.doc -Out DIR/ltm.docx
    uv run --with pypdf python tools/build_law_full.py --sources DIR --gazette-text  # PDF → txt
    uv run python tools/build_law_full.py --sources DIR              # dựng, đối chiếu, ghi
    uv run python tools/build_law_full.py --sources DIR --check      # chỉ đối chiếu, không ghi
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_law_articles as base

ROOT = base.ROOT
OUT = ROOT / "client" / "src" / "cr_client" / "assets" / "law_full.json"
FORMAT = "contract-reviewer/law-full@1"
GAZETTE = "https://congbao.chinhphu.vn/van-ban/{slug}.htm"
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
REPEALED = "(được bãi bỏ)"


# ====================================================================== nguồn
@dataclass(frozen=True)
class Pending:
    """Luật đã thông qua nhưng hôm nay chưa có hiệu lực; đọc từ nguyên văn ở CSDL quốc gia."""

    doc_id: str  # mã văn bản ở CSDL quốc gia
    law: str
    amended: dict[str, str]  # số điều → điều khoản của luật sửa đổi
    amended_from: date
    # (các điều, điều khoản, ngày bãi bỏ có hiệu lực)
    repealed: tuple[tuple[tuple[str, ...], str, date], ...] = ()


def _where(clause: str, nos: str) -> dict[str, str]:
    return dict.fromkeys(nos.split(), clause)


def _span(a: int, b: int) -> tuple[str, ...]:
    return tuple(str(i) for i in range(a, b + 1))


L27 = Pending(
    "b52d7920-eeba-11f1-ae39-9517af95f1bf",
    "27/2026/QH16",
    {
        "6": "khoản 1 Điều 1",
        "94": "khoản 2 Điều 1",
        "133": "khoản 3 Điều 1",
        "135": "khoản 4 Điều 1",
        "137": "khoản 5 Điều 1",
        "241": "khoản 6 Điều 1",
        "256": "khoản 7 Điều 1",
        "260": "khoản 8 Điều 1",
        "267": "khoản 9 Điều 1",
        **_where("khoản 10 Điều 1", "8 22 68 72 96 291 147 153 237"),
    },
    date(2027, 7, 1),
    # các dải Mục, Chương được kiểm lại với cấu trúc văn bản trong check_repeal_ranges()
    (
        (
            ("25", "76", "234", "250", "257", "258", "259", "@Chương VI/Mục 2"),
            "khoản 11 Điều 1 và khoản 1 Điều 5",
            date(2027, 7, 1),
        ),
        (
            ("24", "74", "@Chương II/Mục 2", "@Chương III/Mục 2", "@Chương VII"),
            "khoản 11 Điều 1 và khoản 2 Điều 5",
            date(2028, 1, 1),
        ),
    ),
)
L52 = Pending(
    "b92f8500-f53f-11f1-8820-8728f93350ef",
    "52/2026/QH16",
    {
        **_where(
            "khoản 16 Điều 1",
            "21 61 116 142 143 145 146 147 160 181 213 12 60 76 77 107 177 185",
        ),
        "52": "khoản 1 Điều 1",
        "53": "khoản 2 Điều 1",
        "54": "khoản 3 Điều 1",
        "56": "khoản 4 và khoản 16 Điều 1",
        "57": "khoản 5 Điều 1",
        "73": "khoản 6 Điều 1",
        "92": "khoản 7 và khoản 16 Điều 1",
        "112": "khoản 8 Điều 1",
        "119": "khoản 9 và khoản 16 Điều 1",
        "133": "khoản 10 Điều 1",
        "151": "khoản 11 Điều 1",
        "202": "khoản 12 Điều 1",
        "205": "khoản 13 Điều 1",
        "211": "khoản 14 Điều 1",
        "214": "khoản 15 Điều 1",
    },
    date(2027, 3, 1),
    ((("215", "216"), "điểm đ khoản 16 Điều 1", date(2027, 3, 1)),),
)
L61 = Pending(
    "766eb750-efc1-11f1-a7d9-9fb4dd512324",
    "61/2026/QH16",
    {
        "11": "khoản 1 Điều 1",
        "97": "khoản 2 Điều 1",
        "138": "khoản 3 Điều 1",
        "148": "khoản 5 Điều 1",
        "150": "khoản 6 Điều 1",
        "170": "khoản 7 Điều 1",
        "172": "khoản 8 Điều 1",
        "173": "khoản 9 Điều 1",
        "174": "khoản 10 Điều 1",
        "175": "khoản 11 Điều 1",
        "176": "khoản 12 Điều 1",
        "177": "khoản 13 Điều 1",
        "178": "khoản 14 Điều 1",
        "179": "khoản 15 Điều 1",
        "182": "khoản 16 Điều 1",
        "185": "khoản 17 Điều 1",
        "187": "khoản 18 Điều 1",
        "194": "khoản 19 Điều 1",
        "201": "khoản 20 Điều 1",
        **_where("khoản 21 Điều 1", "181 98 119a 165 169 188 147 196"),
    },
    date(2027, 3, 1),
)
L11 = Pending(
    "9e4921a0-a2b1-11f1-8b6e-45ba51c9efb5",
    "11/2026/QH16",
    _where("khoản 1 Điều 2", "199 200 216 218"),
    date(2027, 3, 1),
)


@dataclass(frozen=True)
class Law:
    src: base.Source
    count: int  # số điều phải có, kể cả điều chèn thêm và điều đã bãi bỏ
    contract_types: list[str]
    docx: str | None = None  # tệp văn bản hợp nhất trong --sources
    slug: str | None = None  # trang Công báo
    text_name: str = ""
    # điều mà bản hợp nhất đã ghi lời văn CHƯA có hiệu lực: lấy từ bản hợp nhất liền trước
    today_from: tuple[tuple[str, ...], str, str, str] | None = None
    pending: tuple[Pending, ...] = ()
    inserted_by: tuple[str, ...] = ()  # luật có tên của điều chèn thêm rồi bị bãi bỏ


LAWS = [
    Law(
        base.LTM,
        324,
        ["SERVICE", "SALE", "NDA", "OTHER"],
        "ltm.docx",
        "van-ban-hop-nhat-so-113-vbhn-vpqh-46050",
        "Văn bản hợp nhất số 113/VBHN-VPQH ngày 27/08/2025",
        pending=(L27,),
    ),
    Law(
        base.BLDS,
        689,
        [],
        text_name="Cơ sở dữ liệu quốc gia về văn bản pháp luật",
        slug="luat-so-91-2015-qh13-18397",
    ),
    Law(
        base.BLLD,
        220,
        ["LABOR"],
        "bll.docx",
        "van-ban-hop-nhat-so-18-vbhn-vpqh-468971",
        "Văn bản hợp nhất số 18/VBHN-VPQH ngày 12/02/2026",
        pending=(L52,),
    ),
    Law(
        base.SHTT,
        240,
        [],
        "shtt.docx",
        "van-ban-hop-nhat-so-160-2026-vbhn-lq-vpqh-470657",
        "Văn bản hợp nhất số 160/2026/VBHN-LQ-VPQH ngày 29/09/2026",
        today_from=(
            ("199", "200", "216", "218"),
            "shtt67.docx",
            "van-ban-hop-nhat-so-67-vbhn-vpqh-469197",
            "Văn bản hợp nhất số 67/VBHN-VPQH năm 2026",
        ),
        pending=(L61, L11),
        inserted_by=("157722", "11716"),
    ),
]


# ====================================================================== đọc .docx
def _clean(s: str) -> str:
    s = unicodedata.normalize("NFC", s).replace("\xa0", " ").replace("\xad", "")
    return re.sub(r"[ \t]+", " ", s).strip()


def _paragraph(p: ET.Element) -> str:
    out = []
    for e in p.iter():
        if e.tag == W + "t":
            out.append(e.text or "")
        elif e.tag == W + "tab":
            out.append(" ")
        elif e.tag in (W + "br", W + "cr"):
            out.append("\n")
        elif e.tag == W + "noBreakHyphen":
            out.append("-")
        elif e.tag == W + "footnoteReference":
            out.append(f"⟦{e.get(W + 'id')}⟧")
    return "".join(out)


def read_docx(path: Path) -> tuple[list[str], dict[str, str]]:
    """(các dòng, footnote theo id); chỗ gắn footnote được đánh dấu ⟦id⟧ trong dòng."""
    with zipfile.ZipFile(path) as z:
        body = ET.fromstring(z.read("word/document.xml"))
        notes = ET.fromstring(z.read("word/footnotes.xml"))
    lines = [_clean(x) for p in body.iter(W + "p") for x in _paragraph(p).split("\n")]
    found = {
        n.get(W + "id", ""): _clean(" ".join(_paragraph(p) for p in n.iter(W + "p"))) for n in notes
    }
    return [x for x in lines if x], {k: v for k, v in found.items() if v}


# ====================================================================== tách điều
@dataclass
class Parsed:
    no: str
    title: str
    lines: list[str]
    where: str  # "Chương VI/Mục 2"
    notes: list[str] = field(default_factory=list)
    # khoản có footnote (khóa: xem clause_key); "*" = cả điều
    marked: dict[str, list[str]] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


_HEAD = re.compile(r"^Điều (\d+)([a-z]?)\s?\.\s?(.*)$")
_PART = re.compile(r"^(Phần thứ [a-zà-ỹ]+|PHẦN THỨ [A-ZÀ-Ỹ]+|Phần [IVX]+)\b", re.UNICODE)
_CHAPTER = re.compile(r"^(?:Chương|CHƯƠNG) ([IVXLC]+)\b")
_GROUP = re.compile(r"^(?:Mục|MỤC) (\d+)\b\.?(.*)$")
_END = re.compile(
    r"^(VĂN PHÒNG QUỐC HỘI|XÁC THỰC VĂN BẢN|CHỦ TỊCH QUỐC HỘI|"
    r"(Bộ luật|Luật) này (đã )?được Quốc hội nước)"
)
_MARK = re.compile(r"\s?⟦(\d+)⟧")


def follows(prev: tuple[int, str] | None, num: int, letter: str) -> bool:
    """(num, letter) là số điều kế tiếp hợp lệ: 86 → 86a → 86b → 87."""
    if prev is None:
        return (num, letter) == (1, "")
    n, x = prev
    if letter == "":
        return num == n + 1
    return num == n and letter == (chr(ord(x) + 1) if x else "a")


def is_heading_caps(line: str) -> bool:
    letters = [c for c in _MARK.sub("", line) if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) >= 0.6 * len(letters)


def clause_key(line: str, current: str) -> str:
    m = re.match(r"^(\d+[a-z]?)\s?\.", _MARK.sub("", line))
    return m.group(1) if m else current


def parse(lines: list[str], prev: tuple[int, str] | None = None, chapter: str = "") -> list[Parsed]:
    out: list[Parsed] = []
    group = ""
    body = False  # đang trong lời văn của một điều
    key = "0"
    for i, raw in enumerate(lines):
        plain = _clean(_MARK.sub("", raw))
        marks = _MARK.findall(raw)
        head = _HEAD.match(plain)
        if head and follows(prev, int(head.group(1)), head.group(2)):
            prev = (int(head.group(1)), head.group(2))
            where = f"Chương {chapter}" + (f"/Mục {group}" if group else "")
            art = Parsed(head.group(1) + head.group(2), head.group(3).strip(), [], where)
            if marks:
                art.marked["*"] = marks
            out.append(art)
            body, key = True, "0"
            continue
        after = lines[i + 1] if i + 1 < len(lines) else ""
        if _PART.match(plain) and (is_heading_caps(after) or is_heading_caps(plain)):
            chapter = group = ""
            body = False
            continue
        if (m := _CHAPTER.match(plain)) and (is_heading_caps(after) or is_heading_caps(plain)):
            chapter, group, body = m.group(1), "", False
            continue
        if (m := _GROUP.match(plain)) and (
            is_heading_caps(m.group(2)) if m.group(2).strip(" .") else is_heading_caps(after)
        ):
            group, body = m.group(1), False
            continue
        if _END.match(plain):
            if prev is not None:
                break
            continue
        if not body or not plain:
            continue
        art = out[-1]
        key = clause_key(plain, key)
        art.lines.append(plain)
        if marks:
            art.marked.setdefault(key, []).extend(marks)
    return out


def original(doc_id: int, raw: Path) -> list[Parsed]:
    data = json.loads((raw / f"{doc_id}.json").read_text(encoding="utf-8"))["data"]
    return parse(base.html_to_text(data["documentContent"]["content"]).split("\n"))


# ====================================================================== đối chiếu
def signature(s: str) -> str:
    """Chữ cái + chữ số + %, không kể cách đặt dấu thanh oa/oe/uy, dấu câu, khoảng trắng."""
    s = base.normalize_tone(s)
    return "".join(c for c in s if c.isalnum() or c == "%")


def clauses(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    key = "0"
    for x in lines:
        key = clause_key(x, key)
        out[key] = out.get(key, "") + signature(x)
    return out


def whole_article(a: Parsed, notes: dict[str, str]) -> list[str]:
    """Footnote nói cả điều được sửa, bổ sung hoặc bãi bỏ (không phải chỉ tên điều, cụm từ)."""
    return [notes[i] for i in a.marked.get("*", []) if notes[i].startswith("Điều này")]


def compare(old: Parsed | None, new: Parsed, notes: dict[str, str]) -> list[str]:
    """Các khoản khác bản gốc mà không có footnote giải thích."""
    if whole_article(new, notes):
        return []
    if old is None:
        return ["không có trong bản gốc và không có chú thích bổ sung"]
    bad = []
    if signature(old.title) != signature(new.title) and "*" not in new.marked:
        bad.append("tên")
    a, b = clauses(old.lines), clauses(new.lines)
    for k in [*a, *(x for x in b if x not in a)]:
        if a.get(k) != b.get(k) and k not in new.marked:
            bad.append(k)
    return bad


# Khác bản gốc ở CSDL quốc gia, không có footnote, đã đọc từng chỗ: CSDL thiếu hoặc gõ nhầm, lời văn
# của văn bản hợp nhất là đúng. Khóa (mã điều, khoản) phải khớp đúng danh sách tìm được.
DATABASE_ERRORS = {
    ("LTM2005-77", "0"): "CSDL thiếu đoạn cuối, sau “là thành viên,”",
    ("SHTT2005-45", "3"): "CSDL gõ “đồng chủ sở hữu những tác phẩm”",
    ("SHTT2005-47", "3"): "CSDL gõ “đồng chủ sở hữu những tác phẩm”",
    ("SHTT2005-221", "0"): "CSDL ghi “tháng 07”, văn bản hợp nhất ghi “tháng 7”",
}

# Lỗi của chính văn bản hợp nhất (đã xem bản PDF ký số): sửa theo bản gốc, ghi vào note.
FIXES: dict[str, list[tuple[str, str]]] = {
    "BLLD2019-42": [
        ("\nKhủng hoảng hoặc suy thoái", "\na) Khủng hoảng hoặc suy thoái"),
        ("\nThực hiện chính sách, pháp luật", "\nb) Thực hiện chính sách, pháp luật"),
    ],
    "SHTT2005-203": [("có quyền yên cầu Tòa án", "có quyền yêu cầu Tòa án")],
    # CSDL quốc gia cắt cụt giữa câu; phần sau lấy từ Công báo số 1243–1246 ngày 28/12/2015
    "BLDS2015-374": [
        (
            "tài sản đã được gửi giữ tại",
            "tài sản đã được gửi giữ tại nơi nhận gửi giữ theo quy định tại khoản 2 Điều 355 của "
            "Bộ luật này.",
        )
    ],
    "BLDS2015-550": [
        (
            "bên nhận gia công có thể gửi sản phẩm đó tại",
            "bên nhận gia công có thể gửi sản phẩm đó tại nơi nhận gửi giữ và phải báo ngay cho "
            "bên đặt gia công. Nghĩa vụ giao sản phẩm hoàn thành khi đáp ứng được các điều kiện đã "
            "thỏa thuận và bên đặt gia công đã được thông báo. Bên đặt gia công phải chịu mọi chi "
            "phí phát sinh từ việc gửi giữ.",
        )
    ],
}
FIX_NOTES = {
    "BLLD2019-42": "Văn bản hợp nhất thiếu ký hiệu điểm a), b) ở khoản 2; đã ghi lại theo bản gốc.",
    "BLDS2015-374": "Cơ sở dữ liệu quốc gia thiếu phần cuối câu; đã bổ sung theo Công báo.",
    "BLDS2015-550": "Cơ sở dữ liệu quốc gia thiếu phần cuối khoản 2; đã bổ sung theo Công báo.",
    "SHTT2005-203": "Văn bản hợp nhất gõ nhầm “yên cầu” ở khoản 5; đã sửa thành “yêu cầu”.",
}


def fix_lines(code: str, a: Parsed) -> None:
    for old, new in FIXES.get(code, []):
        text = a.text
        if text.count(old) != 1:
            raise SystemExit(f"{code}: cần đúng 1 chỗ {old!r} để sửa, thấy {text.count(old)}")
        a.lines = text.replace(old, new).split("\n")


# ====================================================================== điều sẽ bị sửa, bãi bỏ
def unquoted(text: str) -> str:
    """Bỏ lời văn mới đặt trong ngoặc kép (nhiều dòng), chỉ còn câu lệnh sửa đổi."""
    out, depth = [], 0
    for c in text:
        if c == "“":
            depth += 1
        elif c == "”":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(c)
    return "".join(out)


def mentioned(pending: Pending, raw: Path) -> tuple[set[str], str]:
    """Số điều mà phần sửa luật này nhắc tới trong nguyên văn luật sửa đổi."""
    data = json.loads((raw / f"{pending.doc_id}.json").read_text(encoding="utf-8"))["data"]
    if data["docNum"] != pending.law:
        raise SystemExit(f"{pending.doc_id}: {data['docNum']} ≠ {pending.law}")
    text = base.html_to_text(data["documentContent"]["content"])
    article = "2" if pending is L11 else "1"
    part = text[re.search(rf"(?m)^Điều {article}\. ", text).end() :]
    part = part[: re.search(r"(?m)^Điều \d+\. (?!.*”)", unquoted_lines(part)).start()]
    if pending is L11:  # khoản 1 sửa Luật SHTT, từ khoản 2 là luật khác
        part = part[: re.search(r"(?m)^2\. ", part).start()]
    found = set(re.findall(r"Điều (\d+[a-z]?)", unquoted(part)))
    return found, text


def unquoted_lines(text: str) -> str:
    """Như ``unquoted`` nhưng giữ nguyên độ dài, để vị trí tìm được dùng lại trên ``text``."""
    out, depth = [], 0
    for c in text:
        if c == "“":
            depth += 1
        out.append(c if depth == 0 or c == "\n" else "·")
        if c == "”":
            depth = max(0, depth - 1)
    return "".join(out)


def expand(items: tuple[str, ...], arts: list[Parsed]) -> list[str]:
    out = []
    for x in items:
        if x.startswith("@"):
            inside = [a.no for a in arts if (a.where + "/").startswith(x[1:] + "/")]
            if not inside:
                raise SystemExit(f"Không thấy {x[1:]}")
            out += inside
        else:
            out.append(x)
    return out


# ====================================================================== dựng dữ liệu
_BY = re.compile(
    r"Luật [^;“”]*?số (\d+/\d{4}/QH\d+)[^;“”]*?có hiệu lực kể từ ngày (\d+) tháng (\d+) năm (\d+)"
)


def amendments(notes: list[str]) -> dict[str, date]:
    found = {}
    for n in notes:
        for law, d, m, y in _BY.findall(n):
            found[law] = date(int(y), int(m), int(d))
    return dict(sorted(found.items(), key=lambda x: x[1]))


def fill_repealed_group(arts: list[Parsed], old: dict[str, Parsed], notes: dict[str, str]) -> None:
    """Mục bị bãi bỏ trọn: văn bản hợp nhất chỉ ghi tên Mục, footnote liệt kê các điều."""
    for i, n in notes.items():
        if m := re.match(r"Mục này bao gồm các điều ([\d, và]+) được bãi bỏ", n):
            for no in re.findall(r"\d+", m.group(1)):
                a = Parsed(no, old[no].title, [REPEALED], old[no].where, marked={"*": [i]})
                notes[i] = "Điều này" + n[m.end() - len(" được bãi bỏ") :]
                arts.append(a)
    arts.sort(key=lambda a: (int(re.match(r"\d+", a.no).group()), a.no))


def lines_with_gap(lines: list[str], notes: dict[str, str]) -> list[list[str]]:
    """Cắt văn bản tại Mục bị bãi bỏ trọn để phần sau được đánh số tiếp từ điều kế tiếp."""
    for i, x in enumerate(lines):
        if _GROUP.match(_MARK.sub("", x)) and REPEALED in x:
            return [lines[:i], lines[i + 1 :]]
    return [lines]


def consolidated(law: Law, raw: Path, name: str) -> tuple[list[Parsed], dict[str, str]]:
    lines, notes = read_docx(raw / name)
    parts = lines_with_gap(lines, notes)
    arts = parse(parts[0])
    if len(parts) == 2:
        nos = [n for v in notes.values() if v.startswith("Mục này") for n in re.findall(r"\d+", v)]
        last = max(int(n) for n in nos if int(n) < 400 and int(n) > int(arts[-1].no))
        arts += parse(parts[1], (last, ""), arts[-1].where.split("/")[0].split()[-1])
    return arts, notes


def build_law(law: Law, raw: Path, today: date) -> tuple[list[dict], list[str]]:
    src = law.src
    old = {a.no: a for a in original(src.doc_id, raw)}
    problems: list[str] = []
    notes: dict[str, str] = {}
    if law.docx is None:
        arts = list(old.values())
        for a in arts:
            fix_lines(f"{src.prefix}-{a.no}", a)
        problems += check_gazette(arts, raw / "blds_gazette.txt")
    else:
        arts, notes = consolidated(law, raw, law.docx)
        fill_repealed_group(arts, old, notes)
    replaced = {}
    if law.today_from:
        nos, name, _slug, _label = law.today_from
        prior, prior_notes = consolidated(law, raw, name)
        prior_by = {a.no: a for a in prior}
        now_by = {a.no: a for a in arts}
        differ = sorted(
            k
            for k in now_by.keys() | prior_by.keys()
            if k not in now_by
            or k not in prior_by
            or signature(now_by[k].title + now_by[k].text)
            != signature(prior_by[k].title + prior_by[k].text)
        )
        if differ != sorted(nos):
            problems.append(f"{src.prefix}: hai bản hợp nhất khác nhau ở {differ}, cần {nos}")
        replaced = {no: (prior_by[no], prior_notes) for no in nos}

    seen_errors = set()
    out = []
    titles = {}
    for doc in law.inserted_by:
        data = json.loads((raw / f"{doc}.json").read_text(encoding="utf-8"))["data"]
        text = base.html_to_text(data["documentContent"]["content"])
        for no, title in re.findall(r"(?m)^“?Điều (\d+[a-z])\. ?(.+)$", text):
            titles.setdefault(no, title.strip(" ”.;"))
    amended = {no: (p, c) for p in law.pending for no, c in p.amended.items()}
    ending = {
        no: (p, c, d)
        for p in law.pending
        for items, c, d in p.repealed
        for no in expand(items, arts)
    }
    for p in law.pending:
        found, _text = mentioned(p, raw)
        listed = set(p.amended) | {x for i, _c, _d in p.repealed for x in i if x[0] != "@"}
        # Điều 86, 294 của Luật Thương mại chỉ nằm trong cụm từ bị thay
        if found != listed:
            problems.append(f"{p.law}: luật nhắc {sorted(found - listed)}, thừa {listed - found}")

    for a in arts:
        code = f"{src.prefix}-{a.no}"
        label, slug = law.text_name, law.slug
        a_notes = notes
        if a.no in replaced:
            a, a_notes = replaced[a.no]
            label, slug = law.today_from[3], law.today_from[2]
        if law.docx:
            fix_lines(code, a)
        for k in compare(old.get(a.no), a, a_notes) if law.docx else []:
            if (code, k) in DATABASE_ERRORS:
                seen_errors.add((code, k))
            else:
                problems.append(f"{code} khoản {k}: khác bản gốc, không có chú thích")
        mine = [a_notes[i] for ids in a.marked.values() for i in ids]
        by = amendments([n for n in mine if not n.startswith(("Điều 3 của", "Điều 50 của"))])
        future = [x for x, d in by.items() if d > today]
        if future:
            problems.append(f"{code}: lời văn theo luật chưa có hiệu lực {future}")
        repealed = a.title == REPEALED or a.lines == [REPEALED]
        whole = amendments(whole_article(a, a_notes))
        note = [f"Lời văn theo {label}."]
        effective_to = amended_from = None
        status = "IN_FORCE"
        title = a.title
        if repealed:
            [(by_law, day)] = whole.items() if len(whole) == 1 else [list(whole.items())[-1]]
            title = old[a.no].title if a.no in old else titles.get(a.no, "")
            status, effective_to = "EXPIRED", day - timedelta(days=1)
            note = [f"Đã bị bãi bỏ từ {day:%d/%m/%Y} theo Luật số {by_law} ({label})."]
        elif by:
            changes = ", ".join(f"Luật số {x} (hiệu lực {d:%d/%m/%Y})" for x, d in by.items())
            note.append(f"Đã được sửa đổi, bổ sung bởi {changes}.")
        if code in FIX_NOTES:
            note.append(FIX_NOTES[code])
        if not repealed and a.no in amended:
            p, clause = amended[a.no]
            amended_from = p.amended_from
            note.append(
                f"Sẽ được sửa đổi, bổ sung từ {amended_from:%d/%m/%Y} theo {clause} "
                f"Luật số {p.law}; từ ngày đó phải đối chiếu lời văn mới."
            )
        if not repealed and a.no in ending:
            p, clause, day = ending[a.no]
            effective_to = day - timedelta(days=1)
            note.append(f"Sẽ bị bãi bỏ từ {day:%d/%m/%Y} theo {clause} Luật số {p.law}.")
        text = REPEALED if repealed else a.text
        if not title or not text:
            problems.append(f"{code}: thiếu tên hoặc lời văn")
        started = max(whole.values()) if whole and not repealed else src.effective_from
        out.append(
            {
                "code": code,
                "law_name": src.law_name,
                "article_no": a.no,
                "title": title,
                "text": text,
                "effective_from": started.isoformat(),
                "effective_to": effective_to.isoformat() if effective_to else None,
                "amended_from": amended_from.isoformat() if amended_from else None,
                "status": status,
                "contract_types": law.contract_types,
                "source_url": GAZETTE.format(slug=slug)
                if law.docx
                else base.PAGE.format(id=src.doc_id),
                "checked_on": today.isoformat(),
                "note": " ".join(note),
            }
        )
    expected_errors = {k for k in DATABASE_ERRORS if k[0].startswith(src.prefix + "-")}
    if law.docx and seen_errors != expected_errors:
        problems.append(f"{src.prefix}: DATABASE_ERRORS không còn khớp {expected_errors}")
    problems += check_shape(law, out)
    return out, problems


def check_shape(law: Law, arts: list[dict]) -> list[str]:
    """Đủ số điều, liên tục, không sót chú thích, số trang hay điều khác nằm lẫn trong lời văn."""
    bad = []
    prev = None
    for a in arts:
        m = re.fullmatch(r"(\d+)([a-z]?)", a["article_no"])
        here = (int(m.group(1)), m.group(2))
        if not follows(prev, *here):
            bad.append(f"{a['code']}: không nối tiếp {prev}")
        prev = here
        lines = a["text"].split("\n")
        for x in lines:
            if (
                re.search(r"⟦|⟧|CÔNG BÁO/|VĂN PHÒNG QUỐC HỘI|<[a-z/]", x)
                or re.fullmatch(r"\d{1,3}", x)
                or _CHAPTER.match(x)
                or (_GROUP.match(x) and len(x) < 12)
                or re.match(r"^\d+ (Điều|Khoản|Điểm) này được", x)
            ):
                bad.append(f"{a['code']}: dòng lạ {x[:70]!r}")
    if len(arts) != law.count:
        bad.append(f"{law.src.prefix}: {len(arts)} điều, cần {law.count}")
    return bad


def check_gazette(arts: list[Parsed], path: Path) -> list[str]:
    """Bộ luật Dân sự: từng điều ở CSDL quốc gia so với bản đăng Công báo số 1243–1246."""
    lines = []
    raw = path.read_text(encoding="utf-8").replace("Ð", "Đ")  # PDF dùng nhầm chữ Eth cho Đ
    # lời dẫn cuối số báo thứ nhất, nằm giữa Điều 364
    raw = re.sub(r"\(Xem tiếp Công báo số.*?năm 2015 Bộ luật dân sự", "", raw, flags=re.S)
    for x in raw.replace("\f", "\n").split("\n"):
        x = _clean(re.sub(r"\d*\s*CÔNG BÁO/Số [\d +]+/Ngày \d+-\d+-\d+\s*\d*", "", x))
        if x and not re.fullmatch(r"\d{1,3}", x):
            lines.append(x)
    # PDF ngắt dòng giữa tên điều nên chỉ so gộp tên + lời văn
    printed = {a.no: signature(a.title + a.text) for a in parse(lines)}
    bad = []
    for a in arts:
        if printed.get(a.no) != signature(a.title + a.text):
            bad.append(f"BLDS2015-{a.no}: khác bản Công báo")
    return bad


def build(raw: Path, today: date) -> tuple[dict, list[str]]:
    articles, problems, sources = [], [], []
    curated = {a["code"]: a for a in json.loads(base.OUT.read_text("utf-8"))["articles"]}
    for law in LAWS:
        arts, bad = build_law(law, raw, today)
        problems += bad
        for i, a in enumerate(arts):
            mine = curated.pop(a["code"], None)
            if mine is None:
                continue
            # điều chọn lọc: giữ đúng lời văn, ghi chú mô hình đã học; phải trùng chữ với toàn văn
            if signature(mine["title"] + mine["text"]) != signature(a["title"] + a["text"]):
                problems.append(f"{a['code']}: khác law_articles.json")
            for k in ("effective_from", "effective_to", "amended_from", "status"):
                if mine.get(k) != a[k]:
                    problems.append(f"{a['code']}: {k} {mine.get(k)} ≠ {a[k]}")
            arts[i] = {**a, **mine, "contract_types": a["contract_types"]}
        gone = sum(a["status"] == "EXPIRED" for a in arts)
        print(
            f"{law.src.law_name}: {len(arts)} điều, {gone} đã bãi bỏ, "
            f"{sum(a['amended_from'] is not None for a in arts)} sắp sửa, "
            f"{sum(a['effective_to'] is not None for a in arts) - gone} sắp bãi bỏ"
        )
        sources.append({"law": law.src.law_name, "text": law.text_name, "articles": len(arts)})
        articles += arts
    if curated:
        problems.append(f"Không có trong toàn văn: {sorted(curated)}")
    data = {
        "format": FORMAT,
        "note": (
            "Toàn văn bốn luật từ Công báo điện tử và Cơ sở dữ liệu quốc gia về văn bản pháp luật, "
            f"sinh bằng tools/build_law_full.py, đối chiếu ngày {today:%d/%m/%Y}. Dữ liệu tham "
            "khảo cho rà soát, không thay thế tư vấn pháp lý."
        ),
        "sources": sources,
        "articles": articles,
    }
    return data, problems


# ====================================================================== tải nguồn
def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def download(raw: Path) -> None:
    """Tải phần còn thiếu. Chỉ gọi hai trang chính thức, không gửi gì của dự án."""
    raw.mkdir(parents=True, exist_ok=True)
    ids = [str(x.src.doc_id) for x in LAWS]
    ids += [p.doc_id for x in LAWS for p in x.pending] + [i for x in LAWS for i in x.inserted_by]
    for i in ids:
        if not (path := raw / f"{i}.json").exists():
            path.write_bytes(_get(base.API.format(id=i)))
    wanted = [(x.docx or "blds.docx", x.slug) for x in LAWS]
    wanted += [(x.today_from[1], x.today_from[2]) for x in LAWS if x.today_from]
    for name, slug in wanted:
        stem = name.removesuffix(".docx")
        if any(raw.glob(f"{stem}.doc*")) or any(raw.glob(f"{stem}*.pdf")):
            continue
        page = html.unescape(_get(GAZETTE.format(slug=slug)).decode("utf-8"))
        links = dict.fromkeys(
            re.findall(r'href="(https://[^"]+file_name=[^"]+\.(?:docx?|pdf))"', page)
        )
        word = [u for u in links if u.endswith((".doc", ".docx"))]
        for n, url in enumerate(word[:1] or links):
            path = raw / f"{stem}{n or ''}.{url.rsplit('.', 1)[1]}"
            path.write_bytes(_get(url))
            print("Đã tải", path.name)


def gazette_text(raw: Path) -> None:
    from pypdf import PdfReader  # chỉ cho bước này: uv run --with pypdf

    pages = [
        p.extract_text() or "" for f in sorted(raw.glob("blds*.pdf")) for p in PdfReader(f).pages
    ]
    text = unicodedata.normalize("NFC", "\f".join(pages))
    (raw / "blds_gazette.txt").write_text(text, encoding="utf-8")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sources", type=Path, required=True, help="thư mục chứa văn bản nguồn")
    ap.add_argument("--download", action="store_true", help="tải nguồn còn thiếu rồi dừng")
    ap.add_argument("--gazette-text", action="store_true", help="trích PDF Công báo rồi dừng")
    ap.add_argument("--check", action="store_true", help="chỉ đối chiếu, không ghi file")
    ap.add_argument("--today", type=date.fromisoformat, default=date.today())
    args = ap.parse_args()
    if args.download:
        download(args.sources)
        return 0
    if args.gazette_text:
        gazette_text(args.sources)
        return 0
    data, problems = build(args.sources, args.today)
    if problems:
        print(f"{len(problems)} chỗ chưa giải thích được, không ghi:", *problems, sep="\n  ")
        return 1
    if not args.check:
        text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
        OUT.write_text(text, encoding="utf-8", newline="\n")
        print(f"Đã ghi {len(data['articles'])} điều vào {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
