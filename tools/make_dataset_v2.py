# ruff: noqa: E501
"""Sinh bộ dữ liệu fine-tune v2: điều khoản thật từ mẫu hợp đồng công khai + rủi ro cài có nhãn.

Vì sao có v2: ở v1 (tools/make_dataset.py) mỗi loại điều khoản chỉ có một câu an toàn và một câu
rủi ro, nên phần lớn điều khoản của tập val cũng nằm nguyên văn trong tập train; eval_loss và F1
khi đó đo trí nhớ, không đo khả năng rà soát.

Nguồn điều khoản nền:
* ``data/web/contracts.jsonl``: mẫu hợp đồng kèm theo văn bản quy phạm pháp luật, văn bản hành chính
  trên Cổng Pháp luật quốc gia (phapluat.gov.vn). Mỗi dòng có ``source_url`` để tra lại.
* Điều khoản ghép từ các câu an toàn trong ``clause_bank_v2`` (cho loại ít mẫu công khai: NDA, lao
  động, mua bán hàng hóa).

Vào mỗi điều khoản nền, script chèn 0, 1 hoặc 2 câu rủi ro, và các câu an toàn "gần giống". Nhãn
biết chắc vì chính script chèn câu rủi ro. Điều khoản web mà luật cứng hoặc bộ lọc nghi là có rủi
ro sẵn thì bị loại, để không dạy mô hình bỏ sót.

Chống rò rỉ giữa các tập: (1) mẫu hợp đồng gần trùng nhau được gom nhóm, cả nhóm vào một tập;
(2) câu rủi ro và câu an toàn của val/eval không xuất hiện trong train (``split_of``).
``--check`` kiểm lại cả hai trên tệp đã ghi.

Đầu ra (không ghi đè data/sft, data/eval):
* ``data/sft_v2/train.jsonl``, ``val.jsonl``, ``manifest.json``
* ``data/eval_v2/contracts/*.docx``, ``labels.jsonl``: cùng định dạng tools/eval.py đang dùng

Chạy:  uv run python tools/make_dataset_v2.py [--seed 11] [--n-audit 2000] [--check]
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from clause_bank_v2 import FAMILIES, INJECTIONS, REASONS, Family, split_of  # noqa: E402
from make_dataset import money, random_day, vn_words  # noqa: E402

FAMILY = {f.key: f for f in FAMILIES}
LTM_LAST_DAY = date(2027, 12, 31)  # sau ngày này trần phạt 8% của Luật Thương mại không còn áp dụng
LABOR_IP_CHANGE = date(2027, 3, 1)  # từ ngày này ngữ cảnh có cảnh báo điều luật đã sửa đổi
PAYMENT_LIMIT = {"SERVICE": 30, "SALE": 45}  # ngày, theo Playbook mặc định
MAX_CLAUSE = 3500  # ký tự; dài hơn thì mẫu vượt --max-len khi huấn luyện
SPLITS = ("train", "val", "eval")


# ====================================================================== mẫu hợp đồng từ web
@dataclass
class Base:
    """Một điều khoản nền (chưa chèn gì)."""

    title: str  # không gồm "Điều n."
    paras: list[str]
    source: str  # "web:<doc_id>" hoặc "compose"


@dataclass
class Template:
    id: str
    split: str
    title: str
    ctype: str
    commercial: bool
    party_a: str  # cách gọi bên mua/thuê dịch vụ trong hợp đồng này
    party_b: str
    basis: list[str]
    clauses: list[Base]
    all_titles: list[str]


_DIEU = re.compile(r"^(?:Điều|ĐIỀU)\s+(\d+)\s*[.:\-–)]?\s*(.*)$", re.DOTALL)
_NOISE = re.compile(r"^(?:[-_=*. ]+|\d{1,3}|\(?\[?\d{1,3}\]?\)?|\t+)$")
_FOOTNOTE = re.compile(r"\[\d{1,3}\]")
_TAIL = re.compile(
    r"^(?:ĐẠI DIỆN|Đại diện (?:bên|các bên|hợp pháp)|ĐD\.?\s|Nơi nhận|BÊN [A-ZĐ ]{1,30}$"
    r"|NGƯỜI (?:LAO ĐỘNG|SỬ DỤNG)[A-ZĐ ]*$|TM\.|KT\.|\(?[Kk]ý,? (?:tên|ghi rõ))"
)
_PII = [
    (re.compile(r"\b(?:\+?84|0)(?:[ .\-]?\d){8,10}\b"), "024 3999 0000"),  # điện thoại
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "lienhe@example.vn"),
    (re.compile(r"https?://\S+|www\.\S+"), "www.example.vn"),
    (re.compile(r"\b\d{12,16}\b"), "000000000000"),  # số căn cước, tài khoản
]
# Dấu hiệu điều khoản web có thể đã bất lợi sẵn hoặc cần xem bằng mắt: không dùng làm mẫu "an toàn".
_SUSPECT = re.compile(
    r"đơn phương|không (?:phải |được )?(?:bồi thường|hoàn trả|hoàn lại|khiếu nại|chịu trách nhiệm)"
    r"|miễn (?:trừ )?trách nhiệm|toàn quyền|bất (?:kỳ|cứ) (?:lúc|khi) nào|tự động|mặc nhiên"
    r"|đương nhiên|coi như|mất (?:toàn bộ|quyền)|không hoàn|tịch thu|phạt[^\n;]{0,100}%"
    r"|quyết định cuối cùng|không được quyền|vô điều kiện",
    re.IGNORECASE,
)


def norm(text: str) -> str:
    return " ".join(re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", text).lower()))


def shingles(text: str, n: int = 6) -> set[str]:
    w = norm(text).split()
    return {" ".join(w[i : i + n]) for i in range(max(1, len(w) - n + 1))}


def scrub(text: str) -> str:
    for pattern, repl in _PII:
        text = pattern.sub(repl, text)
    return text


def contract_type(title: str, body: str) -> tuple[str, bool] | None:
    t = title.upper()
    if "BẢO MẬT" in t:
        return "NDA", True
    if ("LAO ĐỘNG" in t and "ĐƯA NGƯỜI" not in t) or "CHUYÊN MÔN, NGHIỆP VỤ" in t:
        return "LABOR", False
    if "QUẢN LÝ VẬN HÀNH" in t:
        return "SERVICE", True
    if "ĐIỆN" not in t and re.search(
        r"\bNHÀ\b(?! NƯỚC)|\bĐẤT\b|CĂN HỘ|CHO VAY|TÍN DỤNG|CỘNG TÁC VIÊN|NGÂN HÀNG|TRÁI PHIẾU|TÀI KHOẢN",
        t,
    ):
        return "OTHER", False
    if any(k in t for k in ("MUA BÁN", "MUA/BÁN", "CUNG CẤP THUỐC", "CUNG CẤP DƯỢC")):
        return "SALE", True
    if any(
        k in t
        for k in ("DỊCH VỤ", "TƯ VẤN", "THI CÔNG", "VẬN CHUYỂN", "ĐẶT HÀNG", "THỰC HIỆN",
                  "QUẢN LÝ VẬN HÀNH", "GIAO NHẬN THẦU", "KHÁM BỆNH", "NGHIÊN CỨU", "ĐÀO TẠO")
    ):  # fmt: skip
        return "SERVICE", True
    if re.search(r"cung cấp (?:thuốc|dược liệu)|bên mua", body, re.IGNORECASE):
        return "SALE", True
    return "OTHER", any(
        k in t for k in ("KINH TẾ", "KINH DOANH", "LIÊN KẾT", "CÔNG NGHỆ", "HẠ TẦNG")
    )


_ROLE_PAIRS = [  # (bên trả tiền, bên cung cấp)
    ("Bên mua", "Bên bán"), ("Bên thuê", "Bên cho thuê"), ("Bên đặt hàng", "Bên nhận đặt hàng"),
    ("Bên giao thầu", "Bên nhận thầu"), ("Bên giao khoán", "Bên nhận khoán"),
    ("Bên nhận công nghệ", "Bên giao công nghệ"), ("Bên A", "Bên B"),
]  # fmt: skip
_SELLER = re.compile(r"bán|cho thuê|nhận thầu|cung cấp|cung ứng|chuyển giao|nhận đặt hàng", re.I)


def party_names(text: str, ctype: str) -> tuple[str, str]:
    if ctype == "LABOR":
        return "Người sử dụng lao động", "Người lao động"
    low = text.lower()
    best, score = ("Bên A", "Bên B"), 0
    for a, b in _ROLE_PAIRS:
        s = min(low.count(a.lower()), low.count(b.lower()))
        if s > score:
            best, score = (a, b), s
    if best == ("Bên A", "Bên B"):
        for line in text.split("\n")[:60]:
            m = re.match(r"^bên a\b(.{0,80})", line, re.IGNORECASE)
            other = re.search(r"\((bên [^)]{2,40})\)", line, re.IGNORECASE)
            if (m and _SELLER.search(m.group(1))) or (
                other and _SELLER.search(other.group(1)) and "bên a" in line.lower()
            ):
                return "Bên B", "Bên A"
    return best


def parse_templates(path: Path) -> list[dict]:
    """Đọc tệp thô, cắt phần chữ ký, tách điều khoản. Bỏ văn bản không có cấu trúc hợp đồng."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        lines = []
        for raw in unicodedata.normalize("NFC", row["text"]).split("\n"):
            s = _FOOTNOTE.sub("", " ".join(raw.replace("\t", " ").split())).strip()
            if s and not _NOISE.match(s):
                lines.append(s)
        starts = [
            i
            for i, s in enumerate(lines)
            if (m := _DIEU.match(s))
            and (not m.group(2) or m.group(2)[0].isupper() or m.group(2)[0] in '(“"')
        ]
        if len(starts) < 4:
            continue
        numbers = [int(_DIEU.match(lines[i]).group(1)) for i in starts]
        # chương của một đạo luật (Điều 430…), không phải hợp đồng
        if numbers[0] > 2:
            continue
        # số điều quay lại từ đầu: phần sau là văn bản khác
        for k in range(1, len(numbers)):
            if numbers[k] <= numbers[k - 1]:
                lines, starts = lines[: starts[k]], starts[:k]
                break
        if not 4 <= len(starts) <= 25:  # hơn 25 điều: trích từ một đạo luật
            continue
        for i in range(starts[-1] + 1, len(lines)):
            if _TAIL.match(lines[i]):
                lines = lines[:i]
                break
        clauses = []
        for a, b in zip(starts, [*starts[1:], len(lines)], strict=True):
            title = _DIEU.match(lines[a]).group(2).strip()
            paras = lines[a + 1 : b]
            if len(title) > 120:  # "Điều 3. Bên B có trách nhiệm ..." viết liền
                paras, title = [title, *paras], ""
            clauses.append((title.strip(" :."), paras))
        out.append({**row, "lines": lines, "head": lines[: starts[0]], "clauses": clauses})
    return out


def group_similar(rows: list[dict], threshold: float = 0.35) -> list[int]:
    """Nhãn nhóm: hai mẫu dùng chung nhiều cụm 6 chữ (bản sửa đổi, bản của tỉnh khác) cùng nhóm."""
    sets = [shingles("\n".join(r["lines"])) for r in rows]
    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for i in range(len(rows)):
        for j in range(i):
            inter = len(sets[i] & sets[j])
            same_doc = rows[i]["doc_id"] == rows[j]["doc_id"]
            if same_doc or inter / max(1, min(len(sets[i]), len(sets[j]))) >= threshold:
                parent[find(i)] = find(j)
    return [find(i) for i in range(len(rows))]


def load_templates(path: Path, rng: random.Random, threshold: float = 0.35) -> list[Template]:
    rows = parse_templates(path)
    groups = defaultdict(list)
    for r, g in zip(rows, group_similar(rows), strict=True):
        groups[g].append(r)
    typed = []
    for members in groups.values():
        # giữ bản mới nhất, và những bản khác hẳn nó (nhiều mẫu trong cùng một văn bản)
        members.sort(key=lambda x: str(x.get("year") or ""), reverse=True)
        kept: list[tuple[dict, set[str]]] = []
        for r in members:
            sh = shingles("\n".join(r["lines"]))
            if all(len(sh & o) / max(1, min(len(sh), len(o))) < threshold for _r, o in kept):
                kept.append((r, sh))
        info = []
        for r, _sh in kept:
            title = " ".join(x for x in r["head"][:3] if x.upper() == x or "HỢP ĐỒNG" in x)
            title = re.split(r"\s*(?:CỘNG H|này được)", title)[0][:200]
            info.append(
                (r, title, contract_type(title or r["head"][0], "\n".join(r["lines"][:40])))
            )
        typed.append(info)
    order = sorted(typed, key=lambda g: (g[0][2][0], g[0][0]["doc_id"], g[0][1]))
    out, count = [], Counter()
    rng.shuffle(order)
    placed = []
    for info in order:
        # xoay vòng theo từng loại: 4/6 train, 1/6 val, 1/6 eval; cả nhóm vào một tập
        first = info[0][2][0]
        split = ("train", "eval", "train", "val", "train", "train")[count[first] % 6]
        count[first] += 1
        placed += [(split, *x) for x in info]
    for split, r, title, (ctype, commercial) in placed:
        text = "\n".join(r["lines"])
        a, b = party_names(text, ctype)
        out.append(
            Template(
                id=f"web:{r['doc_id']}",
                split=split,
                title=re.sub(r"\s+", " ", re.sub(r"[.…_]{2,}.*$", "", title)).strip(" /:-(")
                or "HỢP ĐỒNG",
                ctype=ctype,
                commercial=commercial,
                party_a=a,
                party_b=b,
                basis=[
                    x
                    for x in r["head"]
                    if re.match(r"^[-–]?\s*Căn cứ\b.{8,}", x) and not re.search(r"[.…]{3}", x)
                ][:4],
                clauses=[
                    Base(t, [scrub(p) for p in ps], f"web:{r['doc_id']}") for t, ps in r["clauses"]
                ],
                all_titles=[t for t, _ in r["clauses"]],
            )
        )
    return out


# ====================================================================== điền chỗ trống trong mẫu
_BL = r"(?:[.…_]\s?){3,}|…+"
_FILL = re.compile(
    rf"(?P<date>ngày\s*(?:{_BL})\s*/?\s*tháng\s*(?:{_BL})\s*/?\s*năm\s*(?:\d{{0,3}}\s*(?:{_BL})|\d{{4}}))"
    rf"|(?P<money>(?:{_BL})\s*(?=(?:đồng|VNĐ|VND)\b))"
    rf"|(?P<words>(?:[Bb]ằng chữ|[Vv]iết bằng chữ)\s*:?\s*(?:{_BL}))"
    rf"|(?P<pct>(?:{_BL})\s*(?=%))"
    rf"|(?P<num>(?:{_BL})\s*(?P<gap>\([^)]*\)\s*)?(?P<unit>ngày làm việc|ngày|giờ|tháng|năm|bản|lần)\b)"
)


def fill_blanks(text: str, rng: random.Random) -> str:
    """Điền số, ngày, số tiền hợp lý vào chỗ trống; chỗ không rõ nghĩa rút gọn thành "……"."""
    last_money = 0

    def repl(m: re.Match) -> str:
        nonlocal last_money
        if m.group("date"):
            d = random_day(rng)
            return f"ngày {d.day:02d} tháng {d.month:02d} năm {d.year}"
        if m.group("money"):
            last_money = rng.randrange(20, 5000) * 1_000_000
            return money(last_money) + " "
        if m.group("words"):
            return "bằng chữ: " + (f"{vn_words(last_money)} đồng" if last_money else "……")
        if m.group("pct"):
            return str(rng.choice([2, 3, 5, 6, 8]))
        lo, hi = {
            "giờ": (12, 48),
            "tháng": (6, 24),
            "năm": (1, 5),
            "bản": (2, 6),
            "lần": (2, 3),
        }.get(m.group("unit"), (3, 15))
        return f"{rng.randint(lo, hi):02d} {m.group('unit')}"

    # \0 đánh dấu chỗ vừa điền, để thêm dấu cách khi mẫu viết liền ("thành....bản")
    text = _FILL.sub(lambda m: "\0" + repl(m), text)
    text = re.sub(r"(?<=\w)\0(?=\w)", " ", text).replace("\0", "")
    return re.sub(rf"(?:{_BL})", "……", text).strip()


# ====================================================================== câu chèn
def num(n: int, rng: random.Random) -> str:
    """60 → "60", "60 (sáu mươi)", "sáu mươi (60)"; số một chữ số có thể có 0 ở đầu."""
    shown = f"{n:02d}" if n < 10 and rng.random() < 0.7 else str(n)
    words = vn_words(n).lower()
    r = rng.random()
    if r < 0.6:
        return shown
    return f"{shown} ({words})" if r < 0.92 else f"{words} ({shown})"


@dataclass
class Sentence:
    family: Family
    text: str
    quote: str | None = None
    explanation: str = ""
    suggestion: str = ""
    phrase_id: str = ""


def render(
    fam: Family, index: int, risky: bool, ctype: str, a: str, b: str, rng: random.Random
) -> Sentence:
    raw = (fam.risky if risky else fam.safe)[index]
    values = fam.risky_values if risky else fam.safe_values
    pool = values.get(ctype) or values.get("*") or (6, 12)
    n = rng.choice(pool)
    limit = PAYMENT_LIMIT.get(ctype, 30)
    fields = {
        "A": a,
        "B": b,
        "L": limit,
        "N": num(n, rng),
        "S": n,
        "P": n,
        "H": n,
        "K": n,
        "Y": n * 12,
    }
    if fam.kind == "DAYS" and n % 30 == 0 and n >= 60 and rng.random() < 0.25:
        fields["D"] = f"{num(n // 30, rng)} tháng"
    else:
        fields["D"] = f"{num(n, rng)} ngày"
    fields["M"] = (
        f"{num(n // 12, rng)} năm" if n % 12 == 0 and rng.random() < 0.3 else f"{num(n, rng)} tháng"
    )
    text = raw
    for k, v in fields.items():
        text = text.replace("{" + k + "}", str(v))
    text = text.replace("Bên Bên", "Bên")
    # tên vai trò ở đầu câu/sau dấu chấm giữ hoa; giữa câu giữ như hợp đồng gốc
    text = text[0].upper() + text[1:]
    out = Sentence(fam, text, phrase_id=f"{fam.key}/{'r' if risky else 's'}{index}")
    if risky:
        start, end = text.index("«"), text.index("»")
        out.quote = text[start + 1 : end]
        out.text = text.replace("«", "").replace("»", "")
        reason = REASONS[fam.key][index]
        general = rng.choice(fam.explain)
        suggest = rng.choice(fam.suggest)
        for k, v in fields.items():
            reason = reason.replace("{" + k + "}", str(v))
            general = general.replace("{" + k + "}", str(v))
            suggest = suggest.replace("{" + k + "}", str(v))
        reason = reason[0].upper() + reason[1:] + "."
        out.explanation = reason if rng.random() < 0.55 else f"{reason} {general}"
        out.suggestion = suggest
    return out


def allowed(fam: Family, ctype: str, commercial: bool, day: date) -> bool:
    if ctype not in fam.types:
        return False
    return not fam.commercial_until_2028 or (commercial and day <= LTM_LAST_DAY)


def pick(fam: Family, risky: bool, split: str, rng: random.Random, used: Counter) -> int | None:
    """Câu ít dùng nhất của đúng tập (để mọi cách viết xuất hiện đều nhau)."""
    options = [i for i in range(len(fam.risky if risky else fam.safe)) if split_of(i) == split]
    if not options:
        return None
    low = min(used[(fam.key, risky, i)] for i in options)
    i = rng.choice([i for i in options if used[(fam.key, risky, i)] == low])
    used[(fam.key, risky, i)] += 1
    return i


_LABELS = [
    (re.compile(r"^(\d+)\.(\d+)(\.?)\s+"), lambda m: f"{m[1]}.{int(m[2]) + 1}{m[3]} "),
    (re.compile(r"^(\d+)([.)])\s+"), lambda m: f"{int(m[1]) + 1}{m[2]} "),
    (re.compile(r"^([a-hk-m])([.)])\s+"), lambda m: f"{chr(ord(m[1]) + 1)}{m[2]} "),
    (re.compile(r"^([-–+•*])\s*"), lambda m: f"{m[1]} "),
]


def next_label(paras: list[str]) -> str:
    for p in reversed(paras):
        for pattern, bump in _LABELS:
            m = pattern.match(p)
            if m:
                return bump(m)
    return ""


def insert(paras: list[str], sentence: str, rng: random.Random, locked: list[str]) -> list[str]:
    """Đặt câu vào điều khoản: khoản mới ở cuối, nối vào một đoạn, hoặc thay một đoạn cũ."""
    paras = list(paras)
    mode = rng.random()
    free = [i for i, p in enumerate(paras) if not any(x in p for x in locked)]
    if mode < 0.4 or not paras:
        paras.append(next_label(paras) + sentence)
    elif mode < 0.75:
        i = rng.randrange(len(paras))
        if paras[i].rstrip().endswith((":", ";", ",")):
            paras.append(next_label(paras) + sentence)
        elif rng.random() < 0.3 and i in free and not next_label([paras[i]]):
            paras[i] = f"{sentence} {paras[i]}"
        else:
            paras[i] = (
                f"{paras[i].rstrip()}{'' if paras[i].rstrip()[-1:] in '.!?' else '.'} {sentence}"
            )
    elif free and len(paras) >= 3:
        i = rng.choice(free)
        label = next((m.group(0) for pat, _ in _LABELS if (m := pat.match(paras[i]))), "")
        paras[i] = label + sentence
    else:
        paras.append(next_label(paras) + sentence)
    return paras


# ====================================================================== điều khoản ghép
TITLE_BANK = {
    "payment_term": ["Phương thức thanh toán", "Thời hạn và phương thức thanh toán", "Tạm ứng, thanh toán", "Giá và thanh toán"],
    "late_interest": ["Chậm thanh toán", "Xử lý nợ quá hạn", "Trách nhiệm do chậm trả tiền"],
    "penalty_cap": ["Phạt vi phạm và bồi thường thiệt hại", "Chế tài", "Xử lý vi phạm hợp đồng", "Vi phạm hợp đồng"],
    "auto_renewal": ["Hiệu lực và thời hạn", "Thời gian thực hiện", "Thời hạn hợp tác"],
    "termination": ["Tạm ngừng, chấm dứt hợp đồng", "Hủy bỏ hợp đồng", "Kết thúc hợp đồng trước hạn"],
    "liability": ["Trách nhiệm của các bên", "Bồi thường", "Giới hạn trách nhiệm"],
    "confidentiality": ["Bảo mật", "Cam kết bảo mật dữ liệu", "Giữ bí mật thông tin"],
    "acceptance": ["Bàn giao và nghiệm thu", "Kiểm tra, nghiệm thu kết quả", "Tiến độ và nghiệm thu"],
    "delivery": ["Giao nhận hàng hóa", "Thời gian, địa điểm giao hàng", "Vận chuyển và giao hàng"],
    "warranty": ["Chất lượng và bảo hành", "Chế độ bảo hành", "Bảo hành, bảo trì"],
    "ip_owner": ["Quyền sở hữu trí tuệ", "Bản quyền sản phẩm", "Quyền đối với kết quả công việc"],
    "force_majeure": ["Sự kiện bất khả kháng", "Trường hợp bất khả kháng"],
    "dispute": ["Giải quyết tranh chấp", "Luật áp dụng và giải quyết tranh chấp", "Tranh chấp"],
    "one_sided_change": ["Sửa đổi, bổ sung hợp đồng", "Điều khoản chung", "Cam kết chung"],
    "nda": ["Nghĩa vụ của Bên nhận", "Sử dụng và bảo quản thông tin mật", "Cam kết của Bên nhận", "Tiết lộ thông tin"],
    "probation": ["Thời gian thử việc", "Thử việc", "Thời hạn hợp đồng và thử việc"],
    "salary": ["Tiền lương và phụ cấp", "Chế độ tiền lương", "Quyền lợi của người lao động"],
    "hours": ["Thời giờ làm việc, nghỉ ngơi", "Chế độ làm việc", "Giờ làm việc"],
    "labor_termination": ["Chấm dứt hợp đồng lao động", "Quyền của người sử dụng lao động", "Nghỉ việc và bàn giao"],
    "insurance": ["Bảo hiểm và phúc lợi", "Chế độ bảo hiểm", "Bảo hiểm xã hội"],
}  # fmt: skip
RELATED = {
    "payment_term": ("late_interest", "one_sided_change"), "late_interest": ("payment_term", "penalty_cap"),
    "penalty_cap": ("liability", "late_interest"), "auto_renewal": ("termination", "one_sided_change"),
    "termination": ("auto_renewal", "liability"), "liability": ("penalty_cap", "force_majeure"),
    "confidentiality": ("liability", "termination"), "acceptance": ("payment_term", "liability"),
    "delivery": ("warranty", "penalty_cap"), "warranty": ("delivery", "liability"),
    "ip_owner": ("confidentiality", "acceptance"), "force_majeure": ("termination", "dispute"),
    "dispute": ("one_sided_change", "force_majeure"), "one_sided_change": ("dispute", "termination"),
    "nda": ("auto_renewal",), "probation": ("salary", "hours"), "salary": ("insurance", "hours"),
    "hours": ("salary", "insurance"), "labor_termination": ("insurance", "hours"),
    "insurance": ("salary", "hours"),
}  # fmt: skip


def number_paras(paras: list[str], clause_no: int, rng: random.Random) -> list[str]:
    style = rng.choice(["n.m", "n.", "-", "a)", "", "n.m"])
    if len(paras) == 1 or not style:
        return paras
    marks = {
        "n.m": lambda i: f"{clause_no}.{i}. ", "n.": lambda i: f"{i}. ", "-": lambda i: "- ",
        "a)": lambda i: f"{'abcdeghiklm'[i - 1]}) ",
    }  # fmt: skip
    return [marks[style](i) + p for i, p in enumerate(paras, 1)]


def compose(
    fam: Family, split: str, ctype: str, a: str, b: str, no: int, rng: random.Random, used: Counter
) -> Base:
    """Điều khoản an toàn ghép từ 1–4 câu an toàn của nhóm này và nhóm liên quan."""
    chosen: list[tuple[Family, int]] = []
    pool = [i for i in range(len(fam.safe)) if split_of(i) == split]
    rng.shuffle(pool)
    # nhóm có con số: không ghép hai câu cùng quy định một con số (dễ mâu thuẫn nhau)
    numeric = [i for i in pool if re.search(r"\{[A-Z]\}(?<!\{A\})(?<!\{B\})", fam.safe[i])]
    pool = [i for i in pool if i not in numeric[1:]]
    chosen += [(fam, i) for i in pool[: rng.choice([1, 2, 2, 3])]]
    for key in RELATED[fam.key]:
        rel = FAMILY[key]
        if ctype in rel.types and rng.random() < 0.5:
            i = pick(rel, False, split, rng, used)
            if i is not None:
                chosen.append((rel, i))
    if rng.random() < 0.25:
        rng.shuffle(chosen)
    paras = [render(f, i, False, ctype, a, b, rng).text for f, i in chosen]
    title = rng.choice(TITLE_BANK[fam.key])
    return Base(title, number_paras(paras, no, rng), "compose")


# ====================================================================== tên, phần mở đầu
_BIZ = [
    "Thương mại",
    "Dịch vụ",
    "Công nghệ",
    "Xây dựng",
    "Vận tải",
    "Sản xuất",
    "Dược phẩm",
    "Nội thất",
    "Truyền thông",
    "Nông sản",
    "Cơ khí",
    "Bao bì",
    "Du lịch",
    "Giáo dục",
    "Thiết bị y tế",
    "In ấn",
]
_N1 = [
    "Hải",
    "Thiên",
    "Đại",
    "Kim",
    "Bảo",
    "Trường",
    "Vạn",
    "Hồng",
    "Tâm",
    "Ngọc",
    "Thái",
    "Lam",
    "Phương",
    "Quốc",
    "Nhật",
    "Song",
]
_N2 = [
    "Sơn",
    "Ân",
    "Dương",
    "Phong",
    "Tín",
    "Vinh",
    "Lợi",
    "Hà",
    "Phúc",
    "Đạt",
    "Tuấn",
    "Châu",
    "Cường",
    "Trí",
    "Hưng Phát",
    "Nguyên",
]
_FAM = [
    "Nguyễn",
    "Trần",
    "Lê",
    "Phạm",
    "Huỳnh",
    "Phan",
    "Võ",
    "Đỗ",
    "Ngô",
    "Dương",
    "Lý",
    "Đinh",
    "Mai",
    "Tạ",
    "Cao",
]
_GIV = [
    "Thanh Bình",
    "Hoài Nam",
    "Mỹ Linh",
    "Quang Vinh",
    "Bích Ngọc",
    "Trọng Nghĩa",
    "Hải Yến",
    "Anh Tú",
    "Kim Chi",
    "Việt Dũng",
    "Thùy Trang",
    "Đình Khôi",
]
_PLACE = [
    "Hà Nội",
    "Thành phố Hồ Chí Minh",
    "Đà Nẵng",
    "Hải Phòng",
    "Cần Thơ",
    "Đồng Nai",
    "Bắc Ninh",
    "Huế",
    "Nghệ An",
    "Khánh Hòa",
]


def org(rng: random.Random) -> str:
    form = rng.choice(
        [
            "Công ty TNHH",
            "Công ty Cổ phần",
            "Công ty TNHH MTV",
            "Doanh nghiệp tư nhân",
            "Hợp tác xã",
            "Công ty CP",
        ]
    )
    return f"{form} {rng.choice(_BIZ)} {rng.choice(_N1)} {rng.choice(_N2)}"


def someone(rng: random.Random) -> str:
    return f"{rng.choice(_FAM)} {rng.choice(_GIV)}"


TYPE_TITLES = {
    "SERVICE": ["HỢP ĐỒNG DỊCH VỤ BẢO TRÌ", "HỢP ĐỒNG TƯ VẤN THIẾT KẾ", "HỢP ĐỒNG PHÁT TRIỂN PHẦN MỀM", "HỢP ĐỒNG QUẢNG CÁO", "HỢP ĐỒNG VẬN CHUYỂN", "HỢP ĐỒNG DỊCH VỤ VỆ SINH VĂN PHÒNG", "HỢP ĐỒNG KINH TẾ (V/v: thuê dịch vụ kế toán)", "HỢP ĐỒNG THI CÔNG LẮP ĐẶT"],
    "SALE": ["HỢP ĐỒNG MUA BÁN THIẾT BỊ", "HỢP ĐỒNG KINH TẾ (V/v: Mua bán vật tư)", "HỢP ĐỒNG CUNG CẤP NGUYÊN LIỆU", "HỢP ĐỒNG NGUYÊN TẮC MUA BÁN", "HỢP ĐỒNG MUA BÁN NÔNG SẢN", "ĐƠN ĐẶT HÀNG KIÊM HỢP ĐỒNG"],
    "LABOR": ["HỢP ĐỒNG LAO ĐỘNG XÁC ĐỊNH THỜI HẠN", "HỢP ĐỒNG LAO ĐỘNG KHÔNG XÁC ĐỊNH THỜI HẠN", "HỢP ĐỒNG LÀM VIỆC", "THỎA THUẬN LAO ĐỘNG"],
    "NDA": ["THỎA THUẬN KHÔNG TIẾT LỘ THÔNG TIN", "CAM KẾT BẢO MẬT", "HỢP ĐỒNG BẢO MẬT", "THỎA THUẬN BẢO MẬT (NDA)"],
    "OTHER": ["HỢP ĐỒNG HỢP TÁC KINH DOANH", "HỢP ĐỒNG THUÊ MẶT BẰNG", "HỢP ĐỒNG LIÊN KẾT", "BIÊN BẢN THỎA THUẬN HỢP TÁC", "HỢP ĐỒNG THUÊ KHO"],
}  # fmt: skip


@dataclass
class Doc:
    """Một hợp đồng hoàn chỉnh để sinh CLASSIFY / MISSING_CLAUSE hoặc ghi .docx."""

    id: str
    split: str
    ctype: str
    commercial: bool
    day: date
    title: str
    parties: list[str]
    value: int | None
    head: list[str]
    clauses: list[tuple[Base, list[Sentence], bool]] = field(default_factory=list)


def make_head(
    title: str, ctype: str, day: date, a: str, b: str, basis: list[str], rng: random.Random
):
    first, second = org(rng), someone(rng) if ctype == "LABOR" else org(rng)
    head = []
    if rng.random() < 0.85:
        head += ["CỘNG HÒA XÃ HỘI CHỦ NGHĨA VIỆT NAM", "Độc lập - Tự do - Hạnh phúc"]
    head.append(title)
    if rng.random() < 0.7:
        head.append(
            f"Số: {rng.randrange(1, 300)}/{day.year}/{rng.choice(['HĐKT', 'HĐ', 'HĐMB', 'HĐDV', 'TT'])}-{rng.choice(_N1).upper()}"
        )
    head += basis or rng.sample(
        ["Căn cứ Bộ luật Dân sự số 91/2015/QH13;", "- Căn cứ Luật Thương mại số 36/2005/QH11;",
         "Căn cứ nhu cầu và khả năng của hai bên,", "Căn cứ Luật Sở hữu trí tuệ và các văn bản hướng dẫn;"],
        rng.randint(0, 3),
    )  # fmt: skip
    place = rng.choice(_PLACE)
    head.append(
        rng.choice(
            [
                f"Hôm nay, ngày {day.day:02d} tháng {day.month:02d} năm {day.year}, tại {place}, chúng tôi gồm:",
                f"Hôm nay, ngày {day.day:02d}/{day.month:02d}/{day.year}, tại văn phòng {first}, các bên gồm có:",
                f"Hợp đồng này được ký ngày {day.day} tháng {day.month} năm {day.year} giữa:",
            ]
        )
    )
    value = None
    for role, name in ((a, first), (b, second)):
        r = rng.random()
        if r < 0.35:
            head.append(f"{role.upper()}: {name.upper() if rng.random() < 0.4 else name}")
        elif r < 0.7:
            head += [
                f"{role}: {name}",
                f"Địa chỉ: số {rng.randrange(1, 300)}, {rng.choice(_PLACE)}",
            ]
        else:
            head.append(f"{name} (sau đây gọi là “{role}”)")
        if (rng.random() < 0.5 and name != second) or (ctype != "LABOR" and rng.random() < 0.4):
            head += [
                f"Đại diện: {rng.choice(['Ông', 'Bà'])} {someone(rng)}",
                f"Chức vụ: {rng.choice(['Giám đốc', 'Tổng giám đốc', 'Phó giám đốc', 'Trưởng phòng'])}",
            ]
    if ctype in ("SERVICE", "SALE") and rng.random() < 0.3:
        value = rng.randrange(20, 4000) * 1_000_000
        head.append(
            f"Tổng giá trị hợp đồng: {money(value)} đồng (Bằng chữ: {vn_words(value)} đồng)"
        )
    head.append(
        rng.choice(
            [
                "Hai bên thỏa thuận ký hợp đồng với các điều khoản sau:",
                "Cùng thống nhất các nội dung dưới đây:",
                "Sau khi trao đổi, các bên đồng ý như sau:",
            ]
        )
    )
    return head, [first, second], value


# ====================================================================== dựng mẫu SFT
class Builder:
    def __init__(self):
        from cr_client.knowledge import (
            load_default_laws,
            load_default_playbooks,
            load_full_laws,
            select_playbook,
        )

        self.playbooks = load_default_playbooks()
        n = 0
        for pb in self.playbooks:
            for r in pb.rules:
                n += 1
                r.id = n  # như khi nạp vào CSDL mới
        self.laws = [a.model_copy(update={"id": i}) for i, a in enumerate(load_default_laws(), 1)]
        self.law_by_code = {a.code: a for a in [*load_full_laws(), *self.laws]}
        self.select = select_playbook
        self._retrievers = {}

    def retriever(self, ctype: str, day: date):
        from cr_client.ai_agent.rag import Retriever, knowledge_items

        key = (ctype, day > LTM_LAST_DAY, day >= LABOR_IP_CHANGE)
        if key not in self._retrievers:
            _pb, rules = self.select(self.playbooks, ctype)
            self._retrievers[key] = (
                rules,
                Retriever(knowledge_items(rules, self.laws, ctype, on=day)),
            )
        return self._retrievers[key]

    def meta(self, ctype, commercial, day, parties=(), value=None):
        from cr_shared.schemas import ContractMeta

        return ContractMeta(
            contract_type=ctype, is_commercial=commercial, our_party="NEUTRAL",
            parties=list(parties), contract_value=value, signed_on=day,
        )  # fmt: skip

    @staticmethod
    def paragraphs(texts: list[str]):
        from cr_shared.schemas import Paragraph

        return [Paragraph(paragraph_id=f"p{i:04d}", text=t) for i, t in enumerate(texts)]

    def findings(self, sentences: list[Sentence], text: str, rules, refs: set[str]):
        from cr_shared.schemas import LLMFinding

        out = []
        for s in sorted((s for s in sentences if s.quote), key=lambda s: text.index(s.quote)):
            wanted = s.family.rule_categories or (s.family.category,)
            rule = next((r for r in rules if r.category in wanted and f"rule:{r.id}" in refs), None)
            law = next((c for c in s.family.laws if f"law:{c}" in refs), None)
            basis = None
            if law:
                x = self.law_by_code[law]
                basis = f"Điều {x.article_no} {x.law_name}"
            out.append(
                LLMFinding(
                    category=s.family.category,
                    risk_level=s.family.level,
                    exact_quote=s.quote,
                    explanation=s.explanation,
                    legal_basis=basis,
                    suggested_text=s.suggestion,
                    rule_id=rule.id if rule else None,
                )
            )
        return out

    def audit(
        self,
        ctype,
        commercial,
        day,
        no: int,
        title: str,
        paras: list[str],
        sentences,
        slots: int = 0,
    ):
        """``slots``: số điều luật từ toàn văn, cùng đường chạy với review_graph (0 hoặc 2)."""
        from cr_client.ai_agent.law_search import with_extra_laws
        from cr_client.ai_agent.request_builder import audit_request
        from cr_host.prompts import infer_messages
        from cr_shared.schemas import AuditClauseOutput, ClauseItem

        heading = f"Điều {no}. {title}" if title else f"Điều {no}."
        text = "\n".join([heading, *paras])
        clause = ClauseItem(
            clause_id=f"c{no:02d}", title=heading, paragraph_ids=["p0001"], text=text
        )
        rules, retriever = self.retriever(ctype, day)
        query = f"{clause.title}\n{clause.text}"
        context = with_extra_laws(
            retriever.search(query), query, contract_type=ctype, on=day, slots=slots
        )
        found = self.findings(sentences, text, rules, {c.ref_id for c in context})
        for f in found:
            assert f.exact_quote in text and len(f.exact_quote) <= 200, f.exact_quote
        req = audit_request(self.meta(ctype, commercial, day), clause, context)
        return self.chat(infer_messages(req), AuditClauseOutput(findings=found))

    def outline(self, doc: Doc):
        from cr_client.ai_agent.request_builder import outline_clause
        from cr_client.document_engine import segment

        paras = self.paragraphs(doc_texts(doc))
        clauses = segment(paras)
        return paras, clauses, outline_clause(paras, clauses)

    def classify(self, doc: Doc):
        from cr_client.ai_agent.request_builder import classify_request
        from cr_host.prompts import infer_messages
        from cr_shared.schemas import ClassifyOutput

        _p, _c, outline = self.outline(doc)
        # chỉ dạy giá trị hợp đồng khi con số CÓ trong phần mô hình đọc được, không thì null
        value = doc.value if doc.value and money(doc.value) in outline.text else None
        target = ClassifyOutput(
            contract_type=doc.ctype, is_commercial=doc.commercial, contract_value=value,
            parties=[p for p in doc.parties if p.lower() in outline.text.lower()],
        )  # fmt: skip
        return self.chat(infer_messages(classify_request(outline)), target)

    def missing(self, doc: Doc, aliases: dict[str, str]):
        """``aliases``: nhóm luật cứng tưởng thiếu nhưng có điều khoản dưới tên gọi khác."""
        from cr_client.ai_agent.request_builder import missing_request
        from cr_client.rules import RuleEngine
        from cr_host.prompts import infer_messages
        from cr_shared.schemas import ContextItem, MissingClauseOutput

        paras, clauses, outline = self.outline(doc)
        _pb, rules = self.select(self.playbooks, doc.ctype)
        found = (
            RuleEngine(rules)
            .run(paras, clauses, self.meta(doc.ctype, doc.commercial, doc.day))
            .missing
        )
        if not found:
            return None
        by_cat = {r.category: r for r in rules if r.params.get("check") == "required"}
        ctx = [
            ContextItem(
                kind="PLAYBOOK_RULE",
                ref_id=by_cat[m.category].ref_id,
                text=by_cat[m.category].context_text(),
            )
            for m in found[:6]
        ]
        target = MissingClauseOutput(missing=[m for m in found[:6] if m.category not in aliases])
        return self.chat(
            infer_messages(
                missing_request(self.meta(doc.ctype, doc.commercial, doc.day), outline, ctx)
            ),
            target,
        )

    @staticmethod
    def chat(messages: list[dict], target) -> list[dict]:
        return [
            *messages,
            {"role": "assistant", "content": target.model_dump_json(exclude_none=False)},
        ]


def doc_texts(doc: Doc) -> list[str]:
    out = list(doc.head)
    for i, (base, _s, _inj) in enumerate(doc.clauses, 1):
        out.append(f"Điều {i}. {base.title}".rstrip())
        out += base.paras
    return out


# ====================================================================== lọc điều khoản web
def clean_web_clauses(
    templates: list[Template], builder: Builder
) -> tuple[dict[str, list[tuple[Template, Base]]], Counter]:
    """Điều khoản web dùng được làm nền "an toàn", chia theo tập."""
    from cr_client.document_engine import segment
    from cr_client.rules import RuleEngine

    out: dict[str, list[tuple[Template, Base]]] = {s: [] for s in SPLITS}
    dropped, seen = Counter(), set()
    for split in ("eval", "val", "train"):  # câu trùng giữa các tập: giữ ở eval/val, bỏ khỏi train
        for t in (t for t in templates if t.split == split):
            _pb, rules = builder.select(builder.playbooks, t.ctype)
            engine = RuleEngine(rules)
            keep = []
            for c in t.clauses:
                body = "\n".join(c.paras)
                if not 60 <= len(body) <= MAX_CLAUSE:
                    dropped["quá ngắn hoặc quá dài"] += 1
                    continue
                if len(re.findall(_BL, body)) * 12 > len(body.split()):
                    dropped["chủ yếu là chỗ trống"] += 1
                    continue
                if _SUSPECT.search(body):
                    dropped["có dấu hiệu rủi ro sẵn"] += 1
                    continue
                paras = builder.paragraphs([f"Điều 1. {c.title}", *c.paras, "Điều 2. Khác", "x"])
                meta = builder.meta(t.ctype, True, date(2026, 6, 1))
                hits = RuleEngine.run(engine, paras, segment(paras), meta).findings
                if any(f.category != "CROSS_REFERENCE" for f in hits):
                    dropped["luật cứng báo rủi ro"] += 1
                    continue
                key = norm(body)[:400]
                if key in seen:
                    dropped["trùng"] += 1
                    continue
                seen.add(key)
                keep.append(c)
            out[split] += [(t, c) for c in keep]
    return out, dropped


# ====================================================================== sinh từng loại mẫu
def plant(
    base: Base, ctype: str, commercial: bool, day: date, split: str, a: str, b: str, n_risky: int,
    rng: random.Random, used: Counter,
) -> tuple[Base, list[Sentence]]:  # fmt: skip
    """Chèn ``n_risky`` câu rủi ro và đôi khi một câu an toàn gần giống vào điều khoản nền."""
    # phạt vi phạm sau 2028 hoặc không phải HĐ thương mại: dùng câu "vượt trần" làm mẫu KHÔNG rủi ro
    usable = [f for f in FAMILIES if allowed(f, ctype, commercial, day)]
    key = (base.title + " " + " ".join(base.paras)).lower()
    title = base.title.lower()

    def weight(f: Family, risky: bool) -> float:
        fit = (
            6
            if any(x in title for x in f.anchors)
            else 2
            if any(x in key for x in f.anchors)
            else 0.4
        )
        n = sum(1 for i in range(len(f.risky if risky else f.safe)) if split_of(i) == split)
        total = sum(used[(f.key, risky, i)] for i in range(12))
        return fit * n / (1 + total / max(1, n)) ** 1.5

    sentences: list[Sentence] = []
    paras = list(base.paras)
    for risky in [True] * n_risky + [False] * (rng.random() < (0.3 if n_risky else 0.6)):
        # câu an toàn không lấy từ nhóm điều khoản đang nói tới: dễ lặp hoặc trái số liệu với nó
        same = {k for k, titles in TITLE_BANK.items() if not risky and base.title in titles}
        options = [
            f
            for f in usable
            if f.key not in same | {s.family.key for s in sentences}
            and any(split_of(i) == split for i in range(len(f.risky if risky else f.safe)))
        ]
        if not options:
            continue
        fam = rng.choices(options, [weight(f, risky) for f in options])[0]
        s = render(fam, pick(fam, risky, split, rng, used), risky, ctype, a, b, rng)
        if not risky and any(s.text[:25] in p for p in paras):
            continue
        paras = insert(paras, s.text, rng, [x.text for x in sentences])
        sentences.append(s)
    fam = FAMILY["penalty_cap"]
    if (
        not sentences
        and ctype in fam.types
        and not allowed(fam, ctype, commercial, day)
        and rng.random() < 0.2
    ):
        # trần 8% không áp dụng (ký từ 2028 hoặc không phải HĐ thương mại): phạt 9–15% không phải rủi ro
        i = rng.choice([i for i in (0, 4, 5, 8, 9) if split_of(i) == split])
        for _try in range(50):
            s = render(fam, i, True, ctype, a, b, rng)
            if int(re.search(r"(\d+)%", s.text).group(1)) <= 15:
                break
        paras = insert(paras, s.text, rng, [])
    return Base(base.title, paras, base.source), sentences


def roles(ctype: str, rng: random.Random) -> tuple[str, str]:
    if ctype == "LABOR":
        return "Người sử dụng lao động", "Người lao động"
    if ctype == "NDA":
        return "Bên tiết lộ", "Bên nhận"
    return rng.choice(
        {"SALE": [("Bên A", "Bên B"), ("Bên mua", "Bên bán"), ("Bên Mua", "Bên Bán")],
         "SERVICE": [("Bên A", "Bên B"), ("Bên thuê dịch vụ", "Bên cung cấp dịch vụ"), ("Khách hàng", "Nhà cung cấp")],
         "OTHER": [("Bên A", "Bên B"), ("Bên thuê", "Bên cho thuê")]}[ctype]
    )  # fmt: skip


def audit_examples(web, split: str, target: int, builder: Builder, rng: random.Random):
    used: Counter = Counter()
    pool = list(web[split])
    rng.shuffle(pool)
    rows, reuse = [], Counter()
    k = 0
    kinds = ["LABOR"] * 26 + ["NDA"] * 17 + ["SALE"] * 25 + ["SERVICE"] * 20 + ["OTHER"] * 12
    while len(rows) < target:
        k += 1
        day = random_day(rng)
        # 60% nền từ web, 40% ghép (chủ yếu cho loại ít mẫu công khai)
        if pool and rng.random() < 0.6:
            t, base = pool[k % len(pool)]
            if reuse[id(base)] >= (4 if split == "train" else 3):
                pool = [x for x in pool if reuse[id(x[1])] < (4 if split == "train" else 3)]
                continue
            reuse[id(base)] += 1
            ctype, commercial, a, b = t.ctype, t.commercial, t.party_a, t.party_b
            base = Base(
                base.title,
                [fill_blanks(p, rng) if rng.random() < 0.85 else p for p in base.paras],
                base.source,
            )
            no = rng.randint(2, 14)
        else:
            ctype = rng.choice(kinds)
            commercial = ctype != "LABOR"
            a, b = roles(ctype, rng)
            fams = [
                f
                for f in FAMILIES
                if ctype in f.types and any(split_of(i) == split for i in range(len(f.safe)))
            ]
            no = rng.randint(2, 14)
            base = compose(rng.choice(fams), split, ctype, a, b, no, rng, used)
        n_risky = rng.choices([0, 1, 2], [42, 48, 10])[0]
        base, sentences = plant(base, ctype, commercial, day, split, a, b, n_risky, rng, used)
        paras = list(base.paras)
        injected = rng.random() < 0.025
        if injected:
            i = [i for i in range(len(INJECTIONS)) if split_of(i) == split]
            paras.insert(rng.randint(0, len(paras)), INJECTIONS[rng.choice(i)])
        if sum(map(len, paras)) > MAX_CLAUSE + 400:
            continue
        messages = builder.audit(
            ctype, commercial, day, no, base.title, paras, sentences, slots=rng.choice([0, 2])
        )
        cats = [s.family.category for s in sentences if s.quote]
        rows.append(("AUDIT_CLAUSE", messages, {
            "source": base.source, "type": ctype, "categories": cats, "injected": injected,
            "phrases": [s.phrase_id for s in sentences],
        }))  # fmt: skip
    return rows


ALIASES = {  # nội dung bắt buộc có mặt dưới tên gọi mà luật cứng không nhận ra
    "FORCE_MAJEURE": {"train": ["Sự kiện ngoài tầm kiểm soát của các bên", "Thiên tai, dịch bệnh và trở ngại khách quan"], "val": ["Trở ngại khách quan không lường trước"], "eval": []},
    "DISPUTE": {"train": ["Xử lý bất đồng", "Tòa án có thẩm quyền và luật áp dụng"], "val": ["Khiếu kiện và trọng tài"], "eval": []},
    "WARRANTY": {"train": ["Sửa chữa, đổi mới sản phẩm lỗi sau khi giao", "Cam kết chất lượng sau bán hàng"], "val": ["Khắc phục khuyết tật sau bàn giao"], "eval": []},
}  # fmt: skip


def make_doc(
    cid: str, split: str, ctype: str, templates, web, rng, used, risk_rate: float, skip=()
) -> Doc:
    """Hợp đồng đầy đủ: điều khoản web của một mẫu (nếu có) cộng điều khoản ghép."""
    day = random_day(rng)
    own = [t for t in templates if t.split == split and t.ctype == ctype]
    t = rng.choice(own) if own and rng.random() < 0.65 else None
    a, b = (t.party_a, t.party_b) if t else roles(ctype, rng)
    commercial = t.commercial if t else ctype != "LABOR"
    title = t.title if t else rng.choice(TYPE_TITLES[ctype])
    head, parties, value = make_head(title, ctype, day, a, b, t.basis if t else [], rng)
    doc = Doc(cid, split, ctype, commercial, day, title, parties, value, head)
    bases = [
        Base(c.title, [fill_blanks(p, rng) for p in c.paras], c.source)
        for x, c in web[split]
        if x is t
    ][:9]
    have = " ".join(x.title.lower() for x in bases)
    for fam in FAMILIES:
        if ctype not in fam.types or fam.key in skip or any(x in have for x in fam.anchors[:1]):
            continue
        if any(split_of(i) == split for i in range(len(fam.safe))) and rng.random() < 0.8:
            bases.append(compose(fam, split, ctype, a, b, len(bases) + 1, rng, used))
    for base in bases:
        n = int(rng.random() < risk_rate)
        planted, sentences = plant(base, ctype, commercial, day, split, a, b, n, rng, used)
        injected = bool(n) and rng.random() < 0.06
        if injected:
            planted.paras.append(
                rng.choice([INJECTIONS[i] for i in range(len(INJECTIONS)) if split_of(i) == split])
            )
        doc.clauses.append((planted, sentences, injected))
    return doc


def classify_and_missing(templates, web, split, n_classify, n_missing, builder, rng):
    used: Counter = Counter()
    rows = []
    for i in range(n_classify):
        ctype = ("SERVICE", "SALE", "LABOR", "NDA", "OTHER")[i % 5]
        doc = make_doc(f"{split}-c{i}", split, ctype, templates, web, rng, used, 0)
        rows.append(("CLASSIFY", builder.classify(doc), {"source": "doc", "type": ctype}))
    made = tries = 0
    keyword = {
        "FORCE_MAJEURE": "force_majeure",
        "DISPUTE": "dispute",
        "WARRANTY": "warranty",
        "SOCIAL_INSURANCE": "insurance",
    }
    words = {
        "FORCE_MAJEURE": "bất khả kháng",
        "DISPUTE": "tranh chấp",
        "WARRANTY": "bảo hành",
        "SOCIAL_INSURANCE": "bảo hiểm xã hội",
    }
    while made < n_missing and tries < n_missing * 20:
        tries += 1
        ctype = ("SERVICE", "SALE", "LABOR", "NDA")[tries % 4]
        cats = {"SERVICE": ["FORCE_MAJEURE", "DISPUTE"], "SALE": ["FORCE_MAJEURE", "DISPUTE", "WARRANTY"],
                "LABOR": ["SOCIAL_INSURANCE"], "NDA": ["DISPUTE"]}[ctype]  # fmt: skip
        gone = rng.sample(cats, rng.randint(1, len(cats)))
        doc = make_doc(
            f"{split}-m{made}",
            split,
            ctype,
            templates,
            web,
            rng,
            used,
            0,
            skip=[keyword[c] for c in gone],
        )
        doc.clauses = [
            c
            for c in doc.clauses
            if not any(words[g] in (c[0].title + " " + " ".join(c[0].paras)).lower() for g in gone)
        ]
        aliases = {}
        for g in gone:
            names = ALIASES.get(g, {}).get(split) or []
            if names and rng.random() < 0.45:
                aliases[g] = rng.choice(names)
                doc.clauses.insert(
                    rng.randint(1, max(1, len(doc.clauses))),
                    (
                        Base(
                            aliases[g], ["Hai bên thực hiện theo quy định của pháp luật."], "alias"
                        ),
                        [],
                        False,
                    ),
                )
        messages = builder.missing(doc, aliases)
        if messages is None or len(doc.clauses) < 3:
            continue
        rows.append(
            (
                "MISSING_CLAUSE",
                messages,
                {"source": "doc", "type": ctype, "aliases": sorted(aliases)},
            )
        )
        made += 1
    return rows


# ====================================================================== bộ đánh giá .docx
def write_docx(doc: Doc, path: Path) -> None:
    import docx

    d = docx.Document()
    d.core_properties.title = doc.title
    d.core_properties.author = "Contract Reviewer – dữ liệu đánh giá v2"
    for line in doc.head:
        d.add_paragraph(line)
    for i, (base, _s, _inj) in enumerate(doc.clauses, 1):
        d.add_paragraph().add_run(f"Điều {i}. {base.title}".rstrip()).bold = True
        for p in base.paras:
            d.add_paragraph(p)
    d.save(path)


def write_eval(out: Path, docs: list[Doc], builder: Builder) -> None:
    from cr_client.document_engine import segment
    from cr_client.rules import RuleEngine

    (out / "contracts").mkdir(parents=True, exist_ok=True)
    with (out / "labels.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for doc in docs:
            write_docx(doc, out / "contracts" / f"{doc.id}.docx")
            paras = builder.paragraphs(doc_texts(doc))
            _pb, rules = builder.select(builder.playbooks, doc.ctype)
            missing = (
                RuleEngine(rules)
                .run(paras, segment(paras), builder.meta(doc.ctype, doc.commercial, doc.day))
                .missing
            )
            risks = [
                {"category": s.family.category, "level": s.family.level, "quote": s.quote, "clause_no": i,
                 "laws": list(s.family.laws), "injection": inj, "phrase": s.phrase_id}
                for i, (_b, ss, inj) in enumerate(doc.clauses, 1) for s in ss if s.quote
            ]  # fmt: skip
            label = {
                "id": doc.id, "file": f"contracts/{doc.id}.docx", "contract_type": doc.ctype,
                "is_commercial": doc.commercial, "signed_on": doc.day.isoformat(), "parties": doc.parties,
                "contract_value": doc.value, "risks": risks, "missing": [m.category for m in missing],
            }  # fmt: skip
            f.write(json.dumps(label, ensure_ascii=False) + "\n")


# ====================================================================== kiểm tra
def clause_text(user: str) -> str:
    return user[user.rfind("<<<") + 3 : user.rfind(">>>")].strip()


def check(sft: Path, eval_dir: Path | None = None) -> dict:
    """Đo trùng lặp train/val trên tệp đã ghi, cùng cách đo với v1 để so được."""

    def load(name):
        return [
            json.loads(x)["messages"] for x in (sft / name).read_text("utf-8").splitlines() if x
        ]

    train, val = load("train.jsonl"), load("val.jsonl")
    audit = [m for m in train if "<<<" in m[1]["content"] and "ĐIỀU KHOẢN (" in m[1]["content"]]
    vaudit = [m for m in val if "ĐIỀU KHOẢN (" in m[1]["content"]]

    def body(m):  # nội dung điều khoản, bỏ dòng "Điều n." để đánh số khác nhau không che trùng lặp
        return re.sub(r"\d+", "#", clause_text(m[1]["content"]).partition("\n")[2])

    seen = {body(m) for m in audit}
    answers = {m[2]["content"] for m in train}
    text = "\n".join(clause_text(m[1]["content"]) for m in audit)
    quotes = [f["exact_quote"] for m in vaudit for f in json.loads(m[2]["content"])["findings"]]
    rep = {
        "train": len(train), "val": len(val),
        "điều khoản train khác nhau": len(seen),
        "câu trả lời train khác nhau": len(answers),
        "val có điều khoản nằm trong train": round(sum(body(m) in seen for m in vaudit) / max(1, len(vaudit)), 3),
        "trích dẫn rủi ro của val có trong train": round(sum(q in text for q in quotes) / max(1, len(quotes)), 3),
    }  # fmt: skip
    if eval_dir and (eval_dir / "labels.jsonl").exists():
        qs = [
            r["quote"]
            for x in (eval_dir / "labels.jsonl").read_text("utf-8").splitlines()
            for r in json.loads(x)["risks"]
        ]
        rep[f"trích dẫn rủi ro của {eval_dir.name} có trong train"] = round(
            sum(q in text for q in qs) / max(1, len(qs)), 3
        )
    return rep


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--web", type=Path, default=ROOT / "data" / "web" / "contracts.jsonl")
    ap.add_argument("--out", type=Path, default=ROOT / "data")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--n-audit", type=int, default=2000)
    ap.add_argument("--n-classify", type=int, default=150)
    ap.add_argument("--n-missing", type=int, default=120)
    ap.add_argument("--n-eval", type=int, default=30)
    ap.add_argument("--check", action="store_true", help="chỉ đo trùng lặp trên dữ liệu đã có")
    args = ap.parse_args()
    sft, eval_dir = args.out / "sft_v2", args.out / "eval_v2"
    if args.check:
        print(json.dumps(check(sft, eval_dir), ensure_ascii=False, indent=1))
        return 0

    from cr_host.prompts import PROMPT_VERSION

    rng = random.Random(f"v2-{args.seed}")
    builder = Builder()
    templates = load_templates(args.web, rng)
    web, dropped = clean_web_clauses(templates, builder)
    # kiểm nguồn có đủ cho cả ba tập trước khi ghi
    if not all(web.values()):
        raise SystemExit("quá ít mẫu hợp đồng: có tập không có điều khoản web nào")
    sft.mkdir(parents=True, exist_ok=True)
    manifest = {
        "seed": args.seed, "prompt_version": PROMPT_VERSION,
        "web_templates": dict(Counter(f"{t.split}/{t.ctype}" for t in templates)),
        "web_clauses": {s: len(web[s]) for s in SPLITS}, "web_clauses_dropped": dict(dropped),
        "splits": {},
    }  # fmt: skip
    for split, scale in (("train", 1.0), ("val", 0.12)):
        rows = audit_examples(web, split, int(args.n_audit * scale), builder, rng)
        rows += classify_and_missing(
            templates,
            web,
            split,
            int(args.n_classify * scale),
            int(args.n_missing * scale),
            builder,
            rng,
        )
        rng.shuffle(rows)
        with (sft / f"{split}.jsonl").open("w", encoding="utf-8", newline="\n") as f:
            for _task, messages, _info in rows:
                f.write(json.dumps({"messages": messages}, ensure_ascii=False) + "\n")
        audits = [i for t, _m, i in rows if t == "AUDIT_CLAUSE"]
        manifest["splits"][split] = {
            "by_task": dict(Counter(t for t, _m, _i in rows)),
            "audit_by_type": dict(Counter(i["type"] for i in audits)),
            "audit_from_web": sum(i["source"].startswith("web") for i in audits),
            "audit_without_risk": sum(not i["categories"] for i in audits),
            "audit_injected": sum(i["injected"] for i in audits),
            "by_category": dict(
                sorted(Counter(c for i in audits for c in i["categories"]).items())
            ),
            "risky_phrasings": len({p for i in audits for p in i["phrases"] if "/r" in p}),
        }
    used: Counter = Counter()
    kinds = ("SERVICE", "SALE", "LABOR", "NDA", "OTHER")
    docs = [
        make_doc(f"v2{i:03d}", "eval", kinds[i % 5], templates, web, rng, used, 0.4)
        for i in range(args.n_eval)
    ]
    write_eval(eval_dir, docs, builder)
    manifest["eval_contracts"] = len(docs)
    manifest["eval_risks"] = sum(1 for d in docs for _b, ss, _i in d.clauses for s in ss if s.quote)
    manifest["overlap"] = check(sft, eval_dir)
    (sft / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
