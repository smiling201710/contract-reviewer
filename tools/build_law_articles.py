"""Sinh ``client/src/cr_client/assets/law_articles.json`` từ nguyên văn chính thức.

Nguồn: Cơ sở dữ liệu quốc gia về văn bản pháp luật (Bộ Tư pháp). Trang vbpl.vn / phapluat.gov.vn
đọc nội dung qua API công khai ``vbpl-bientap-gateway.moj.gov.vn`` (nhận cả ItemID cũ của
vbpl.vn). Script chỉ đọc JSON trả về và tách văn bản; không chạy gì từ dữ liệu tải về.

Tình trạng sửa đổi, bãi bỏ của từng điều KHÔNG suy ra tự động được từ API: ghi tay trong
``ARTICLES`` sau khi đọc văn bản sửa đổi chính thức, kèm số hiệu văn bản để người sau kiểm lại.

Cách dùng::

    uv run python tools/build_law_articles.py --consolidated vbhn.txt   # tải mới, đối chiếu, ghi
    uv run python tools/build_law_articles.py --raw-dir DIR      # dùng JSON đã tải (DIR/<id>.json)
    uv run python tools/build_law_articles.py --check            # chỉ so với file hiện có
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "client" / "src" / "cr_client" / "assets" / "law_articles.json"
API = "https://vbpl-bientap-gateway.moj.gov.vn/api/qtdc/public/doc/{id}"
PAGE = "https://phapluat.gov.vn/legal-documents/{id}"
FORMAT = "contract-reviewer/law-articles@2"
COMMERCIAL = ["SERVICE", "SALE", "OTHER"]

LTM_REPEAL = (
    "Chương VII Luật Thương mại (chế tài và giải quyết tranh chấp, gồm điều này) bị bãi bỏ theo "
    "khoản 11 Điều 1 Luật số 27/2026/QH16, có hiệu lực từ 01/01/2028 (khoản 2 Điều 5). Hợp đồng "
    "mua bán hàng hóa, cung ứng dịch vụ giao kết từ 01/01/2028 thực hiện theo Bộ luật Dân sự "
    "2015; hợp đồng giao kết trước ngày đó áp dụng pháp luật tại thời điểm giao kết, trừ trường "
    "hợp có thỏa thuận khác (khoản 1 Điều 6 Luật số 27/2026/QH16)."
)
BLLD_52 = (
    "Đã đối chiếu Luật số 52/2026/QH16 (sửa đổi Bộ luật Lao động, hiệu lực 01/03/2027): "
    "không sửa điều này."
)


@dataclass(frozen=True)
class Source:
    doc_id: int
    doc_num: str
    prefix: str
    law_name: str
    effective_from: date


@dataclass(frozen=True)
class Article:
    no: str
    title: str  # tiêu đề chính thức, để chặn nhầm điều khi trang nguồn đổi cấu trúc
    contract_types: list[str] = field(default_factory=list)
    effective_to: date | None = None
    status: str = "IN_FORCE"
    note: str | None = None
    # điều sẽ được sửa từ ngày này theo luật đã thông qua; ``note`` phải nói luật nào
    amended_from: date | None = None
    # (chuỗi trong CSDL nguồn, chuỗi đúng): sửa lỗi gõ của nguồn, phải ghi rõ trong ``note``
    fixes: tuple[tuple[str, str], ...] = ()


LTM = Source(26117, "36/2005/QH11", "LTM2005", "Luật Thương mại 2005", date(2006, 1, 1))
BLDS = Source(95942, "91/2015/QH13", "BLDS2015", "Bộ luật Dân sự 2015", date(2017, 1, 1))
SHTT = Source(16748, "50/2005/QH11", "SHTT2005", "Luật Sở hữu trí tuệ 2005", date(2006, 7, 1))
BLLD = Source(139264, "45/2019/QH14", "BLLD2019", "Bộ luật Lao động 2019", date(2021, 1, 1))

_LTM_END = date(2027, 12, 31)
# Chỉ lấy những điều chưa bị sửa kể từ bản gốc 50/2005/QH11, vì nguồn là văn bản gốc. Điều nào đã
# sửa (vd 19, 20, 47, 123, 139, 148) phải lấy từ văn bản hợp nhất. ``--consolidated`` kiểm việc này.
SHTT_NOTE = (
    "Đã đối chiếu Văn bản hợp nhất số 160/2026/VBHN-LQ-VPQH (gồm các luật sửa đổi "
    "36/2009/QH12, 42/2019/QH14, 07/2022/QH15, 93/2025/QH15, 131/2025/QH15, 11/2026/QH16): "
    "điều này giữ nguyên như bản gốc."
)
SHTT_61 = " Luật số 61/2026/QH16 (hiệu lực 01/03/2027) không sửa điều này."
SHTT_138_NOTE = (
    SHTT_NOTE + " Từ 01/03/2027, khoản 3 Điều 1 Luật số 61/2026/QH16 sửa khoản 2 và bổ sung khoản "
    "3; từ ngày đó phải đối chiếu lời văn mới."
)
SHTT_45_NOTE = (
    "Khoản 3 trong Cơ sở dữ liệu quốc gia bị gõ nhầm “đồng chủ sở hữu những tác phẩm”; ở đây ghi "
    "“đồng chủ sở hữu nhưng tác phẩm” theo Văn bản hợp nhất số 160/2026/VBHN-LQ-VPQH. Văn bản hợp "
    "nhất không ghi nhận sửa đổi nào đối với điều này." + SHTT_61
)
WORKS = ["SERVICE", "OTHER"]  # hợp đồng có thể tạo ra hoặc chuyển giao tài sản trí tuệ
SECRETS = ["NDA", "SERVICE", "LABOR", "OTHER"]
ARTICLES: dict[Source, list[Article]] = {
    LTM: [
        Article("300", "Phạt vi phạm", COMMERCIAL, _LTM_END, note=LTM_REPEAL),
        Article("301", "Mức phạt vi phạm", COMMERCIAL, _LTM_END, note=LTM_REPEAL),
        Article("302", "Bồi thường thiệt hại", COMMERCIAL, _LTM_END, note=LTM_REPEAL),
        Article(
            "306",
            "Quyền yêu cầu tiền lãi do chậm thanh toán",
            COMMERCIAL,
            _LTM_END,
            note=LTM_REPEAL,
        ),
        Article(
            "294",
            "Các trường hợp miễn trách nhiệm đối với hành vi vi phạm",
            COMMERCIAL,
            _LTM_END,
            note=LTM_REPEAL,
        ),
    ],
    BLDS: [
        Article(
            "156",
            "Thời gian không tính vào thời hiệu khởi kiện vụ án dân sự, thời hiệu yêu cầu giải "
            "quyết việc dân sự",
            note="Khoản 1 định nghĩa sự kiện bất khả kháng và trở ngại khách quan.",
        ),
        Article("357", "Trách nhiệm do chậm thực hiện nghĩa vụ trả tiền"),
        Article("387", "Thông tin trong giao kết hợp đồng", ["NDA", "OTHER"]),
        Article("418", "Thoả thuận phạt vi phạm"),
        Article("428", "Đơn phương chấm dứt thực hiện hợp đồng"),
        Article("468", "Lãi suất"),
    ],
    BLLD: [
        Article(
            "21",
            "Nội dung hợp đồng lao động",
            ["LABOR"],
            note=(
                "Luật số 52/2026/QH16 (hiệu lực 01/03/2027) thay cụm từ “Bộ Lao động - Thương "
                "binh và Xã hội” bằng “Bộ Nội vụ” tại khoản 5 (điểm a khoản 16 Điều 1); "
                "các khoản 1–4 không đổi."
            ),
            amended_from=date(2027, 3, 1),
        ),
        Article("25", "Thời gian thử việc", ["LABOR"], note=BLLD_52),
        Article("26", "Tiền lương thử việc", ["LABOR"], note=BLLD_52),
        Article(
            "36",
            "Quyền đơn phương chấm dứt hợp đồng lao động của người sử dụng lao động",
            ["LABOR"],
            note=BLLD_52,
        ),
        Article("105", "Thời giờ làm việc bình thường", ["LABOR"], note=BLLD_52),
    ],
    SHTT: [
        Article(
            "39",
            "Chủ sở hữu quyền tác giả là tổ chức, cá nhân giao nhiệm vụ cho tác giả hoặc giao kết "
            "hợp đồng với tác giả",
            [*WORKS, "LABOR"],
            note=SHTT_NOTE + SHTT_61,
        ),
        Article(
            "45",
            "Quy định chung về chuyển nhượng quyền tác giả, quyền liên quan",
            WORKS,
            note=SHTT_45_NOTE,
            fixes=(("đồng chủ sở hữu những tác phẩm", "đồng chủ sở hữu nhưng tác phẩm"),),
        ),
        Article(
            "46", "Hợp đồng chuyển nhượng quyền tác giả, quyền liên quan", WORKS, note=SHTT_NOTE
        ),
        Article(
            "48", "Hợp đồng sử dụng quyền tác giả, quyền liên quan", WORKS, note=SHTT_NOTE + SHTT_61
        ),
        Article(
            "84",
            "Điều kiện chung đối với bí mật kinh doanh được bảo hộ",
            SECRETS,
            note=SHTT_NOTE + SHTT_61,
        ),
        Article(
            "127",
            "Hành vi xâm phạm quyền đối với bí mật kinh doanh",
            SECRETS,
            note=SHTT_NOTE + SHTT_61,
        ),
        Article(
            "138",
            "Quy định chung về chuyển nhượng quyền sở hữu công nghiệp",
            WORKS,
            note=SHTT_138_NOTE,
            amended_from=date(2027, 3, 1),
        ),
        Article(
            "144",
            "Nội dung hợp đồng sử dụng đối tượng sở hữu công nghiệp",
            WORKS,
            note=SHTT_NOTE + SHTT_61,
        ),
    ],
}

_HEADING = re.compile(r"(?m)^Điều (\d+[a-z]?)\. ?(.*)$")
_SECTION = re.compile(r"(?m)^(?:Chương [IVXLC]+|CHƯƠNG [IVXLC]+|Mục \d+|MỤC \d+)\b")


def html_to_text(content: str) -> str:
    content = re.sub(r"(?is)<(script|style).*?</\1>", "", content)
    content = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>|</li>", "\n", content)
    text = html.unescape(re.sub(r"<[^>]+>", "", content))
    text = unicodedata.normalize("NFC", text).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", x).strip() for x in text.split("\n")]
    return "\n".join(x for x in lines if x)


def split_articles(text: str) -> dict[str, tuple[str, str]]:
    """{số điều: (tiêu đề, nội dung)}; lấy lần xuất hiện đầu tiên, cắt trước Chương/Mục kế tiếp."""
    heads = list(_HEADING.finditer(text))
    out: dict[str, tuple[str, str]] = {}
    for i, m in enumerate(heads):
        no = m.group(1)
        if no in out:
            continue
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        body = _SECTION.split(text[m.end() : end])[0].strip()
        out[no] = (m.group(2).strip(), body)
    return out


def _same(a: str, b: str) -> bool:
    def norm(s: str) -> str:
        return " ".join(unicodedata.normalize("NFC", s).lower().split())

    return norm(a) == norm(b)


# Hai cách đặt dấu thanh cùng một chữ: hoá/hóa, hoè/hòe, huỷ/hủy. Chỉ hai chữ cái liền nhau.
_TONE_PLACEMENT = {
    first[0] + second[i]: first[i] + second[0]
    for first, second in (("oòóỏõọ", "aàáảãạ"), ("oòóỏõọ", "eèéẻẽẹ"), ("uùúủũụ", "yỳýỷỹỵ"))
    for i in range(1, 6)
}
_TONE_RE = re.compile("|".join(_TONE_PLACEMENT))


def normalize_tone(s: str) -> str:
    """Chữ thường, NFC; coi hai cách đặt dấu thanh của oa, oe, uy là một, ngoài ra không gộp gì."""
    s = unicodedata.normalize("NFC", s).lower()
    return _TONE_RE.sub(lambda m: _TONE_PLACEMENT[m.group()], s)


def _letters(s: str) -> str:
    return "".join(c for c in normalize_tone(s) if c.isalpha())


def apply_fixes(body: str, article: Article) -> str:
    """Sửa lỗi gõ đã biết của nguồn; dừng nếu nguồn không còn đúng một chỗ như đã ghi."""
    for old, new in article.fixes:
        if (n := body.count(old)) != 1:
            raise SystemExit(f"Điều {article.no}: cần đúng 1 chỗ {old!r} để sửa, thấy {n}")
        body = body.replace(old, new)
    return body


def check_consolidated(text: str, articles: list[dict], prefix: str) -> list[str]:
    """Đoạn (khoản, điểm) nào của ``articles`` không có nguyên văn trong văn bản hợp nhất.

    Chỉ so chữ cái trong phạm vi đúng điều đó: bản trích từ PDF có số trang, số chú thích xen giữa.
    """
    heads = list(re.finditer(r"(?m)^\s*Điều\s+(\d+[a-z]?)\s*\.", text))
    problems = []
    for a in articles:
        if not a["code"].startswith(prefix + "-"):
            continue
        spans = [
            (m.start(), heads[i + 1].start() if i + 1 < len(heads) else len(text))
            for i, m in enumerate(heads)
            if m.group(1) == a["article_no"]
        ]
        bodies = [_letters(text[s:e]) for s, e in spans]
        lines = [a["title"], *a["text"].split("\n")]
        if not bodies:
            problems.append(f"{a['code']}: không thấy điều này trong văn bản hợp nhất")
            continue
        best = min(([x for x in lines if _letters(x) not in b] for b in bodies), key=len)
        problems += [f"{a['code']}: khác ở “{x[:80]}”" for x in best]
    return problems


def fetch(doc_id: int, raw_dir: Path | None) -> dict:
    if raw_dir is not None:
        return json.loads((raw_dir / f"{doc_id}.json").read_text(encoding="utf-8"))
    import httpx  # chỉ cần khi tải mới

    r = httpx.get(API.format(id=doc_id), timeout=60, follow_redirects=False)
    r.raise_for_status()
    return r.json()


def build(raw_dir: Path | None, checked_on: date) -> dict:
    articles: list[dict] = []
    for src, wanted in ARTICLES.items():
        data = fetch(src.doc_id, raw_dir)["data"]
        if data.get("docNum") != src.doc_num:
            raise SystemExit(f"{src.doc_id}: số hiệu {data.get('docNum')!r} ≠ {src.doc_num}")
        found = split_articles(html_to_text(data["documentContent"]["content"]))
        status_name = (data.get("effStatus") or {}).get("name")
        print(f"{src.doc_num}: {status_name}; cập nhật nguồn {data.get('updatedDate')}")
        for a in wanted:
            if a.no not in found:
                raise SystemExit(f"{src.doc_num}: không thấy Điều {a.no}")
            title, body = found[a.no]
            if not _same(title, a.title):
                raise SystemExit(f"{src.doc_num} Điều {a.no}: tiêu đề {title!r} ≠ {a.title!r}")
            if len(body) < 40:
                raise SystemExit(f"{src.doc_num} Điều {a.no}: nội dung quá ngắn")
            body = apply_fixes(body, a)
            articles.append(
                {
                    "code": f"{src.prefix}-{a.no}",
                    "law_name": src.law_name,
                    "article_no": a.no,
                    "title": title,
                    "text": body,
                    "effective_from": src.effective_from.isoformat(),
                    "effective_to": a.effective_to.isoformat() if a.effective_to else None,
                    "amended_from": a.amended_from.isoformat() if a.amended_from else None,
                    "status": a.status,
                    "contract_types": a.contract_types,
                    "source_url": PAGE.format(id=src.doc_id),
                    "checked_on": checked_on.isoformat(),
                    "note": a.note,
                }
            )
    return {
        "format": FORMAT,
        "note": (
            "Nguyên văn trích từ Cơ sở dữ liệu quốc gia về văn bản pháp luật (Bộ Tư pháp), sinh "
            "bằng tools/build_law_articles.py. Tình trạng sửa đổi, bãi bỏ ghi trong từng điều "
            f"được đối chiếu với văn bản sửa đổi chính thức ngày {checked_on:%d/%m/%Y}. "
            "Đây là dữ liệu tham khảo cho rà soát, không thay thế tư vấn pháp lý."
        ),
        "articles": articles,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw-dir", type=Path, help="thư mục chứa <id>.json đã tải")
    ap.add_argument("--checked-on", type=date.fromisoformat, default=date.today())
    ap.add_argument("--check", action="store_true", help="chỉ so nguyên văn với file hiện có")
    ap.add_argument(
        "--consolidated",
        type=Path,
        help="văn bản hợp nhất Luật Sở hữu trí tuệ (.txt trích từ PDF Công báo) để đối chiếu",
    )
    args = ap.parse_args()
    data = build(args.raw_dir, args.checked_on)
    if args.consolidated:
        text = args.consolidated.read_text(encoding="utf-8")
        problems = check_consolidated(text, data["articles"], SHTT.prefix)
        print("Đối chiếu văn bản hợp nhất:", "\n  ".join(["", *problems]) if problems else "khớp")
        if problems:
            return 1
    elif not args.check:
        ap.error("cần --consolidated khi ghi file: điều của Luật SHTT phải đối chiếu bản hợp nhất")
    if args.check:
        old = json.loads(OUT.read_text(encoding="utf-8"))
        old_text = {a["code"]: a["text"] for a in old["articles"]}
        changed = [a["code"] for a in data["articles"] if old_text.get(a["code"]) != a["text"]]
        print("Khác nguồn:", changed or "không")
        return 1 if changed else 0
    OUT.write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    print(f"Đã ghi {len(data['articles'])} điều vào {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
