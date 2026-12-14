"""Receipt scanning: OCR text -> fields -> pending expense -> owner confirms. Suggests, never auto-saves.
ponytail: regex/keyword extraction, no line items/stock matching; add after benchmarking OCR on real receipts."""
import io, json, re
from datetime import date, datetime, timedelta
from sqlalchemy import select, func
from .db import Expense, Sale, PP
from . import verify

KH = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")
CATEGORIES = ("stock", "rent", "utilities", "transport", "other")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_TOTAL_KW = re.compile(r"total|amount\s*due|grand|សរុប|ទឹកប្រាក់", re.I)
_DATE = re.compile(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})|(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})")
_CAT = [("rent", re.compile(r"rent|ជួល", re.I)), ("utilities", re.compile(r"electric|water|internet|ភ្លើង|អគ្គិសនី|ទឹក", re.I)),
        ("transport", re.compile(r"transport|delivery|ដឹក|ឈ្នួល", re.I))]

def _minor(n: str) -> int: return int(round(float(n.replace(",", "")) * 100))

def parse(text: str, today: date) -> dict:
    text = text.translate(KH); out = {}
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out["currency"] = "USD" if re.search(r"\$|USD", text, re.I) else "KHR"
    # total: biggest number on a "total" line, else biggest number overall (flagged low confidence)
    kw = [float(n.replace(",", "")) for l in lines if _TOTAL_KW.search(l) for n in _NUM.findall(l)]
    allv = [float(n.replace(",", "")) for l in lines for n in _NUM.findall(l) if not _DATE.search(l)]
    if kw: out["total"] = _minor(str(max(kw))); out["total_conf"] = "ok"
    elif allv: out["total"] = _minor(str(max(allv))); out["total_conf"] = "low"
    if m := _DATE.search(text):
        try:
            d, mo, y = (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m.group(1) else (int(m.group(6)), int(m.group(5)), int(m.group(4)))
            y += 2000 if y < 100 else 0
            dt = date(y, mo, d)
            if today - timedelta(days=5 * 365) <= dt <= today: out["date"] = dt.isoformat()  # implausible dates dropped
        except ValueError: pass
    for l in lines:
        if len(re.findall(r"[^\W\d_]", l)) >= 3: out["supplier"] = l[:100]; break
    out["category"] = next((c for c, rx in _CAT if rx.search(text)), "stock")
    return out

def quality(img) -> str | None:
    """Cheap capture check. ponytail: thresholds are guesses, calibrate on real receipt photos."""
    from PIL import ImageFilter, ImageStat
    g = img.convert("L")
    if ImageStat.Stat(g).mean[0] < 60: return "dark"
    if ImageStat.Stat(g.filter(ImageFilter.FIND_EDGES).crop((2, 2, g.width - 2, g.height - 2))).var[0] < 20: return "blurry"  # crop: the edge filter garbles the border

def is_duplicate(s, shop_id: int, exp: Expense) -> bool:
    for e in s.scalars(select(Expense).where(Expense.shop_id == shop_id, Expense.status == "confirmed", Expense.id != exp.id)):
        if exp.phash and e.phash and verify._near(exp.phash, e.phash): return True
        if exp.total and (e.supplier.lower(), e.date, e.total) == (exp.supplier.lower(), exp.date, exp.total): return True
    return False

def process(s, shop, image: bytes, ocr_fn=verify.ocr, today: date | None = None):
    """Returns (pending Expense, warnings list of codes)."""
    from PIL import Image
    today = today or datetime.now(PP).date(); warn, ph, f = [], None, {}
    try:
        img = Image.open(io.BytesIO(image)); img.load(); ph = verify.phash_of(img)
        if q := quality(img): warn.append(q)
        f = parse(ocr_fn(img) or "", today)
    except Exception: warn.append("unreadable")
    if not f.get("total"): warn.append("no_total")
    elif f.get("total_conf") == "low": warn.append("low_total")
    if "date" not in f: warn.append("no_date")
    exp = Expense(shop_id=shop.id, phash=ph, supplier=f.get("supplier", ""), date=date.fromisoformat(f["date"]) if "date" in f else None,
                  category=f.get("category", "stock"), currency=f.get("currency", "KHR"), total=f.get("total"), extracted=json.dumps(f))
    s.add(exp); s.flush()
    if is_duplicate(s, shop.id, exp): warn.append("dup")
    return exp, warn

def apply_edit(exp: Expense, field: str, value: str):
    """Raises ValueError on bad input. Records the correction."""
    old = {"total": exp.total, "date": exp.date and exp.date.isoformat(), "supplier": exp.supplier, "category": exp.category}.get(field)
    if field == "total":
        parts = value.split(); exp.total = _minor(parts[0].translate(KH))
        if exp.total <= 0: raise ValueError
        if len(parts) > 1:
            if parts[1].upper() not in ("KHR", "USD"): raise ValueError
            exp.currency = parts[1].upper()
    elif field == "date": exp.date = date.fromisoformat(value.translate(KH))
    elif field == "supplier" and value: exp.supplier = value[:100]
    elif field == "category" and value in CATEGORIES: exp.category = value
    else: raise ValueError
    exp.edits = json.dumps(json.loads(exp.edits) + [{"field": field, "from": old, "to": value}])

def _fmt(minor, cur): return f"{minor/100:,.2f}" if cur == "USD" else f"{minor//100:,}"

CARD_WARN = {"dark": "ភ្លើងងងឹតពេក សូមថតម្តងទៀត", "blurry": "រូបព្រិល សូមថតម្តងទៀត", "unreadable": "មិនអាចអានរូបភាពបាន",
             "no_total": "រកមិនឃើញចំនួនសរុប", "low_total": "ចំនួនសរុបទុកចិត្តទាប សូមពិនិត្យ", "no_date": "រកមិនឃើញកាលបរិច្ឆេទ",
             "dup": "ស្រដៀងនឹងវិក្កយបត្រដែលបានរក្សាទុករួចហើយ"}

def card(exp: Expense, warn: list[str]) -> str:
    tot = f"{_fmt(exp.total, exp.currency)} {exp.currency}" if exp.total else "?"
    mark = lambda bad: "⚠ " if bad else ""
    lines = ["🧾 វិក្កយបត្រ (រង់ចាំការបញ្ជាក់)",
             f"{mark(not exp.supplier)}អ្នកលក់: {exp.supplier or '?'}",
             f"{mark('no_date' in warn)}កាលបរិច្ឆេទ: {exp.date or '?'}",
             f"{mark(bool({'no_total', 'low_total'} & set(warn)))}សរុប: {tot}", f"ប្រភេទ: {exp.category}"]
    lines += ["⚠ " + CARD_WARN[w] for w in warn if w in CARD_WARN]
    lines.append("កែ: /edit total 12000 [USD] · /edit date 2026-12-10 · /edit supplier ឈ្មោះ · /edit category rent\n(ជាទិន្នន័យចម្លងសម្រាប់ងាយស្រួល មិនមែនឯកសារគណនេយ្យផ្លូវការ)")
    return "\n".join(lines)

def confirm(s, exp: Expense) -> str | None:
    """Returns error code or None when saved."""
    if exp.status != "pending": return "done"
    if not exp.total: return "no_total"
    if is_duplicate(s, exp.shop_id, exp): return "dup"
    exp.date = exp.date or datetime.now(PP).date(); exp.status = "confirmed"

def profit(s, shop_id: int, today: date) -> dict:
    """{'today'|'month': {cur: (sales, expenses)}} in minor units."""
    from .insights import _start
    out = {}
    for name, d0 in (("today", today), ("month", today.replace(day=1))):
        r = {}
        for cur, amt in s.execute(select(Sale.currency, func.sum(Sale.amount)).where(
                Sale.shop_id == shop_id, Sale.created_at >= _start(d0), Sale.created_at < _start(today + timedelta(days=1))).group_by(Sale.currency)):
            r[cur] = [amt, 0]
        for cur, amt in s.execute(select(Expense.currency, func.sum(Expense.total)).where(
                Expense.shop_id == shop_id, Expense.status == "confirmed", Expense.date >= d0, Expense.date <= today).group_by(Expense.currency)):
            r.setdefault(cur, [0, 0])[1] = amt
        out[name] = r
    return out

def profit_text(p: dict) -> str:
    lines = []
    for name, label in (("today", "ថ្ងៃនេះ"), ("month", "ខែនេះ")):
        for cur, (sa, ex) in p[name].items():
            lines.append(f"{label}: លក់ {_fmt(sa, cur)} − ចំណាយ {_fmt(ex, cur)} = {_fmt(sa - ex, cur) if sa >= ex else '-' + _fmt(ex - sa, cur)} {cur}")
    return "\n".join(lines) or "មិនទាន់មានទិន្នន័យ"
