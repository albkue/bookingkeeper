from contextlib import asynccontextmanager
import asyncio, csv, io, os, secrets
from datetime import datetime, timedelta, timezone, date
from decimal import Decimal, InvalidOperation
import httpx
from fastapi import FastAPI, Header, HTTPException, Depends, Request
from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import select, delete, func
from sqlalchemy.exc import IntegrityError
from . import db, invoice, verify, insights, receipts
from .db import Expense, VerificationRequest, Invoice, Shop, Consent, PaymentEvent, Sale, AuditLog, Product, SaleItem, PP

TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TG_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
SUMMARY_HOUR = int(os.getenv("SUMMARY_HOUR", "20"))  # Phnom Penh time
PENDING_DELETE: set[int] = set()  # ponytail: in-memory confirm state, lost on restart; fine for MVP

# Khmer message templates. ponytail: inline dict; move to resource files when translating.
T = {
    "welcome": "សូមស្វាគមន៍! ហាង «{name}» ត្រូវបានបង្កើត។\nដើម្បីអនុញ្ញាតឱ្យកត់ត្រាទិន្នន័យទូទាត់ សូមផ្ញើ /agree",
    "agreed": "បានយល់ព្រម។ ឥឡូវនេះអាចកត់ត្រាការលក់បាន។\n/cash 5000 — លក់ជាសាច់ប្រាក់\n/today — សរុបថ្ងៃនេះ\n/key — កូដផ្ទាំងគ្រប់គ្រង\n/delete — លុបទិន្នន័យ",
    "noshop": "សូមផ្ញើ /start ឈ្មោះហាង ជាមុនសិន",
    "noconsent": "សូមផ្ញើ /agree ជាមុនសិន",
    "bad": "ទម្រង់មិនត្រឹមត្រូវ។ ឧទាហរណ៍: /cash 5000 ឬ /cash 2.5 USD",
    "cash": "បានកត់ត្រា {amt} {cur} (សាច់ប្រាក់)",
    "paid": "ទទួលបាន {amt} {cur} (KHQR)",
    "sum": "សរុបថ្ងៃទី {d}\n{lines}\nចំនួនប្រតិបត្តិការ: {n}\n(ប៉ាន់ស្មាន មិនមែនជាដំណោះស្រាយពន្ធ)",
    "empty": "មិនទាន់មានការលក់",
    "key": "កូដផ្ទាំងគ្រប់គ្រង (រក្សាជាសម្ងាត់): {k}",
    "confirm_del": "លុបទិន្នន័យទាំងអស់មិនអាចត្រឡប់វិញបាន។ ផ្ញើ /delete again ដើម្បីបញ្ជាក់",
    "prod_help": "ទម្រង់: /product ឈ្មោះ តម្លៃ ចំនួន [ចំនួនអប្បបរមា] — ឧ. /product កាហ្វេ 4000 20 5\n/sell ឈ្មោះ ចំនួន · /restock ឈ្មោះ ចំនួន · /stock",
    "prod_ok": "{name}: តម្លៃ {price} ស្តុក {qty}",
    "noprod": "រកមិនឃើញទំនិញ «{name}»",
    "nostock": "ស្តុក «{name}» មិនគ្រប់ (នៅសល់ {qty})",
    "sold": "លក់ {name} ×{n} = {amt} KHR។ នៅសល់ {qty}",
    "low": "⚠ ស្តុកទាប៖ {name} នៅសល់ {qty}",
    "stock_empty": "មិនទាន់មានទំនិញ",
    "nolink": "គ្មានការទូទាត់ KHQR ដែលមិនទាន់ភ្ជាប់ទំនិញ",
    "linked": "ភ្ជាប់ការទូទាត់ {amt} {cur} ជាមួយ {name} ×{n}។ នៅសល់ {qty}",
    "noinvoice": "មិនទាន់មានការលក់សម្រាប់បង្កើតវិក្កយបត្រ",
    "agreed_shots": "បានយល់ព្រមឱ្យពិនិត្យរូបថតការទូទាត់។ ផ្ញើរូបថត (ចំណងជើង = ចំនួនទឹកប្រាក់ ប្រសិនបើចង់)។ មិនរក្សារូបថតទេ រក្សាតែលេខកូដរូប និងព័ត៌មានដែលអាន។",
    "need_shots": "សូមផ្ញើ /agreeshots ជាមុនសិន",
    "label_ok": "បានកត់ត្រាមតិរបស់អ្នក",
    "ins_on": "បើកសេចក្តីសង្ខេបប្រចាំសប្តាហ៍ (រាល់ថ្ងៃអាទិត្យ)។ /insights ដើម្បីមើលឥឡូវ",
    "ins_off": "បានបិទសេចក្តីសង្ខេបប្រចាំសប្តាហ៍",
    "agreed_rcpt": "បានយល់ព្រមឱ្យស្កេនវិក្កយបត្រ។ ផ្ញើរូបថតជាមួយចំណងជើង /receipt  វិក្កយបត្រនឹងមិនត្រូវរក្សាទុកទេ លុះត្រាតែអ្នកបញ្ជាក់",
    "need_rcpt": "សូមផ្ញើ /agreereceipts ជាមុនសិន",
    "no_pending": "គ្មានវិក្កយបត្រដែលរង់ចាំការបញ្ជាក់",
    "saved": "✅ បានរក្សាទុកជាចំណាយ",
    "cancelled": "បានបោះបង់",
    "c_dup": "មិនបានរក្សាទុក: ស្រដៀងនឹងវិក្កយបត្រដែលមានរួចហើយ",
    "c_no_total": "សូមកំណត់ចំនួនសរុបជាមុន: /edit total 12000",
    "deleted": "ទិន្នន័យត្រូវបានលុបរួចរាល់",
}

def to_minor(s) -> int:
    try:
        d = Decimal(str(s))
    except InvalidOperation:
        raise ValueError("amount")
    if d <= 0 or d > Decimal("1000000000"): raise ValueError("amount")
    return int((d * 100).to_integral_value())

def fmt(minor: int, cur: str) -> str:
    return f"{minor/100:,.2f}".rstrip("0").rstrip(".") if cur == "USD" else f"{minor//100:,}"

def utc(d: datetime) -> datetime:
    return (d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d).astimezone(timezone.utc)

def day_bounds(d: date):
    s = datetime(d.year, d.month, d.day, tzinfo=PP)
    return utc(s), utc(s + timedelta(days=1))

def audit(s, shop_id, action, detail=""):
    s.add(AuditLog(shop_id=shop_id, action=action, detail=detail))

def has_consent(s, shop_id, scope="read_payments") -> bool:
    return s.scalar(select(Consent.id).where(Consent.shop_id == shop_id, Consent.scope == scope, Consent.revoked_at.is_(None))) is not None

def summary(s, shop_id, d: date) -> dict:
    a, b = day_bounds(d)
    rows = s.execute(select(Sale.currency, func.sum(Sale.amount), func.count()).where(
        Sale.shop_id == shop_id, Sale.created_at >= a, Sale.created_at < b).group_by(Sale.currency)).all()
    return {"date": d.isoformat(), "totals": {c: t for c, t, _ in rows}, "count": sum(n for *_, n in rows)}

def summary_text(sm) -> str:
    if not sm["count"]: return T["empty"]
    lines = "\n".join(f"{fmt(t, c)} {c}" for c, t in sm["totals"].items())
    return T["sum"].format(d=sm["date"], lines=lines, n=sm["count"])

def low_stock(s, shop_id):
    return s.scalars(select(Product).where(Product.shop_id == shop_id, Product.stock_qty <= Product.low_stock_threshold).order_by(Product.name)).all()

def summary_msg(s, shop_id, d: date) -> str:
    low = "\n".join(T["low"].format(name=p.name, qty=p.stock_qty) for p in low_stock(s, shop_id))
    an = insights.anomaly_text(s, shop_id, d)
    return summary_text(summary(s, shop_id, d)) + ("\n\n" + low if low else "") + ("\n\n" + an if an else "")

def record_payment(s, shop: Shop, source, ref, minor, cur, when=None):
    """Idempotent: returns Sale, or None when duplicate."""
    if not has_consent(s, shop.id): raise PermissionError("consent")
    try:
        with s.begin_nested():
            ev = PaymentEvent(shop_id=shop.id, source=source, external_ref=ref, amount=minor,
                              currency=cur, received_at=utc(when) if when else db.now())
            s.add(ev); s.flush()
            sale = Sale(shop_id=shop.id, event_id=ev.id, amount=minor, currency=cur, method="khqr", created_at=ev.received_at)
            s.add(sale)
    except IntegrityError:
        return None
    return sale

async def tg_send_pdf(chat_id, name, data: bytes):
    if not TG_TOKEN: return
    async with httpx.AsyncClient(timeout=20) as c:
        await c.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendDocument", data={"chat_id": chat_id},
                     files={"document": (name, data, "application/pdf")})

async def tg_send(chat_id, text, buttons=None):
    if not TG_TOKEN: return
    body = {"chat_id": chat_id, "text": text}
    if buttons: body["reply_markup"] = {"inline_keyboard": [[{"text": a, "callback_data": b} for a, b in buttons]]}
    async with httpx.AsyncClient(timeout=10) as c:
        await c.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json=body)

async def tg_download(file_id) -> bytes | None:
    if not TG_TOKEN: return None
    async with httpx.AsyncClient(timeout=20) as c:
        f = (await c.get(f"https://api.telegram.org/bot{TG_TOKEN}/getFile", params={"file_id": file_id})).json()
        if not f.get("ok"): return None
        return (await c.get(f"https://api.telegram.org/file/bot{TG_TOKEN}/{f['result']['file_path']}")).content


async def daily_loop():
    last = None
    while True:
        await asyncio.sleep(60)
        n = datetime.now(PP)
        if n.hour == SUMMARY_HOUR and last != n.date():
            last = n.date()
            with db.Session() as s:
                for sh in s.scalars(select(Shop)):
                    if has_consent(s, sh.id):
                        await tg_send(sh.owner_telegram_id, summary_msg(s, sh.id, n.date()))
                    if n.weekday() == 6 and has_consent(s, sh.id, "insights"):  # weekly digest on Sunday
                        await tg_send(sh.owner_telegram_id, insights.digest(s, sh.id, n.date()))

@asynccontextmanager
async def lifespan(_):
    db.init()
    task = asyncio.create_task(daily_loop())
    yield
    task.cancel()

app = FastAPI(title="KhmerBooks", lifespan=lifespan)

def auth(authorization: str = Header("")) -> Shop:
    with db.Session() as s:
        shop = s.scalar(select(Shop).where(Shop.api_key == authorization.removeprefix("Bearer ").strip()))
    if not shop: raise HTTPException(401, "bad key")
    return shop

class Payment(BaseModel):
    source: str = "bank_forward"
    external_ref: str
    amount: str
    currency: str = "KHR"
    received_at: datetime | None = None

@app.post("/ingest")
async def ingest(p: Payment, shop: Shop = Depends(auth)):
    cur = p.currency.upper()
    if cur not in ("KHR", "USD"): raise HTTPException(422, "currency")
    try: minor = to_minor(p.amount)
    except ValueError: raise HTTPException(422, "amount")
    with db.Session() as s:
        try: sale = record_payment(s, shop, p.source, p.external_ref, minor, cur, p.received_at)
        except PermissionError: raise HTTPException(403, "no consent")
        s.commit()
    if sale: await tg_send(shop.owner_telegram_id, T["paid"].format(amt=fmt(minor, cur), cur=cur))
    return {"duplicate": sale is None}

@app.get("/summary")
def get_summary(day: date | None = None, shop: Shop = Depends(auth)):
    with db.Session() as s:
        return summary(s, shop.id, day or datetime.now(PP).date())

@app.get("/stock")
def get_stock(shop: Shop = Depends(auth)):
    with db.Session() as s:
        return [{"name": p.name, "qty": p.stock_qty, "low": p.stock_qty <= p.low_stock_threshold}
                for p in s.scalars(select(Product).where(Product.shop_id == shop.id).order_by(Product.name))]

@app.get("/invoice/{sale_id}.pdf")
def get_invoice(sale_id: int, shop: Shop = Depends(auth)):
    with db.Session() as s:
        inv = invoice.get_or_create(s, shop.id, sale_id)
        if not inv: raise HTTPException(404)
        pdf = invoice.render(s, shop, inv); s.commit()
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{inv.number}.pdf"'})

@app.get("/forecast")
def get_forecast(shop: Shop = Depends(auth)):
    with db.Session() as s:
        return insights.forecast(s, shop.id, datetime.now(PP).date())

@app.get("/export.csv", response_class=PlainTextResponse)
def export(shop: Shop = Depends(auth)):
    out = io.StringIO(); w = csv.writer(out); w.writerow(["time_phnom_penh", "amount", "currency", "method"])
    with db.Session() as s:
        for r in s.scalars(select(Sale).where(Sale.shop_id == shop.id).order_by(Sale.created_at)):
            w.writerow([utc(r.created_at).astimezone(PP).isoformat(timespec="seconds"), fmt(r.amount, r.currency).replace(",", ""), r.currency, r.method])
    return out.getvalue()

def delete_shop(s, shop_id):
    s.execute(delete(SaleItem).where(SaleItem.sale_id.in_(select(Sale.id).where(Sale.shop_id == shop_id))))
    for m in (Expense, VerificationRequest, Invoice, Sale, Product, PaymentEvent, Consent): s.execute(delete(m).where(m.shop_id == shop_id))
    s.execute(delete(Shop).where(Shop.id == shop_id))
    s.execute(delete(AuditLog).where(AuditLog.shop_id == shop_id))
    audit(s, None, "shop_deleted")  # non-personal record only. ponytail: immediate hard delete; add soft-delete window if required

def stock_cmd(s, shop, cmd, arg):
    toks = arg.split()
    i = next((i for i, w in enumerate(toks) if w.replace(".", "", 1).isdigit()), len(toks))
    name, nums = " ".join(toks[:i]).lower(), toks[i:]  # name = words before first number
    if cmd == "/stock":
        ps = s.scalars(select(Product).where(Product.shop_id == shop.id).order_by(Product.name)).all()
        return "\n".join(f"{'⚠ ' if p.stock_qty <= p.low_stock_threshold else ''}{p.name}: {p.stock_qty}" for p in ps) or T["stock_empty"]
    p = s.scalar(select(Product).where(Product.shop_id == shop.id, Product.name == name)) if name else None
    try:
        if cmd == "/product":
            if not name or len(nums) not in (2, 3) or not all(n.isdigit() for n in nums[1:]): raise ValueError
            price, qty = to_minor(nums[0]), int(nums[1])
            thr = int(nums[2]) if len(nums) == 3 else 5
            if p: p.price, p.stock_qty, p.low_stock_threshold = price, qty, thr
            else: s.add(Product(shop_id=shop.id, name=name, price=price, stock_qty=qty, low_stock_threshold=thr))
            audit(s, shop.id, "product_set")
            return T["prod_ok"].format(name=name, price=fmt(price, "KHR"), qty=qty)
        if len(nums) != 1 or not nums[0].isdigit() or int(nums[0]) < 1: raise ValueError
        n = int(nums[0])
    except ValueError:
        return T["prod_help"]
    if not p: return T["noprod"].format(name=name)
    if cmd == "/link":  # attach latest unlinked KHQR sale to a product and subtract stock
        if p.stock_qty < n: return T["nostock"].format(name=p.name, qty=p.stock_qty)
        sale = s.scalar(select(Sale).where(Sale.shop_id == shop.id, Sale.method == "khqr",
                        ~Sale.id.in_(select(SaleItem.sale_id))).order_by(Sale.created_at.desc(), Sale.id.desc()).limit(1))
        if not sale: return T["nolink"]
        p.stock_qty -= n; s.add(SaleItem(sale_id=sale.id, product_id=p.id, qty=n, price=p.price)); audit(s, shop.id, "link_sale")
        msg = T["linked"].format(amt=fmt(sale.amount, sale.currency), cur=sale.currency, name=p.name, n=n, qty=p.stock_qty)
        return msg + ("\n" + T["low"].format(name=p.name, qty=p.stock_qty) if p.stock_qty <= p.low_stock_threshold else "")
    if cmd == "/restock":
        p.stock_qty += n; audit(s, shop.id, "restock")
        return T["prod_ok"].format(name=p.name, price=fmt(p.price, "KHR"), qty=p.stock_qty)
    if p.stock_qty < n: return T["nostock"].format(name=p.name, qty=p.stock_qty)
    p.stock_qty -= n
    sale = Sale(shop_id=shop.id, amount=p.price * n, currency="KHR", method="cash"); s.add(sale); s.flush()
    s.add(SaleItem(sale_id=sale.id, product_id=p.id, qty=n, price=p.price)); audit(s, shop.id, "item_sale")
    msg = T["sold"].format(name=p.name, n=n, amt=fmt(sale.amount, "KHR"), qty=p.stock_qty)
    return msg + ("\n" + T["low"].format(name=p.name, qty=p.stock_qty) if p.stock_qty <= p.low_stock_threshold else "")

def handle(s, uid: int, text: str) -> str:
    cmd, _, arg = text.strip().partition(" ")
    cmd = cmd.split("@")[0].lower(); arg = arg.strip()
    shop = s.scalar(select(Shop).where(Shop.owner_telegram_id == uid))
    if cmd == "/start":
        if not shop:
            shop = Shop(name=(arg or "My shop")[:100], owner_telegram_id=uid, api_key=secrets.token_urlsafe(32))
            s.add(shop); s.flush(); audit(s, shop.id, "shop_created")
        return T["welcome"].format(name=shop.name)
    if not shop: return T["noshop"]
    if cmd == "/agree":
        if not has_consent(s, shop.id):
            s.add(Consent(shop_id=shop.id, scope="read_payments")); audit(s, shop.id, "consent_granted")
        return T["agreed"]
    if cmd == "/agreeshots":
        if not has_consent(s, shop.id, "screenshots"):
            s.add(Consent(shop_id=shop.id, scope="screenshots")); audit(s, shop.id, "consent_screenshots")
        return T["agreed_shots"]
    if cmd == "/agreereceipts":
        if not has_consent(s, shop.id, "receipts"):
            s.add(Consent(shop_id=shop.id, scope="receipts")); audit(s, shop.id, "consent_receipts")
        return T["agreed_rcpt"]
    if cmd == "/key": return T["key"].format(k=shop.api_key)
    if cmd == "/delete":
        if uid not in PENDING_DELETE:
            PENDING_DELETE.add(uid); return T["confirm_del"]
        PENDING_DELETE.discard(uid); delete_shop(s, shop.id); return T["deleted"]
    if not has_consent(s, shop.id): return T["noconsent"]
    if cmd == "/cash":
        parts = arg.split()
        try:
            minor = to_minor(parts[0]); cur = (parts[1] if len(parts) > 1 else "KHR").upper()
            if cur not in ("KHR", "USD"): raise ValueError
        except (IndexError, ValueError): return T["bad"]
        s.add(Sale(shop_id=shop.id, amount=minor, currency=cur, method="cash")); audit(s, shop.id, "cash_sale")
        return T["cash"].format(amt=fmt(minor, cur), cur=cur)
    if cmd == "/profit": return receipts.profit_text(receipts.profit(s, shop.id, datetime.now(PP).date()))
    if cmd == "/edit":
        exp = s.scalar(select(Expense).where(Expense.shop_id == shop.id, Expense.status == "pending").order_by(Expense.id.desc()).limit(1))
        if not exp: return T["no_pending"]
        field, _, val = arg.partition(" ")
        try: receipts.apply_edit(exp, field.lower(), val.strip())
        except (ValueError, IndexError): return T["bad"]
        return receipts.card(exp, [])
    if cmd == "/insights":
        if arg == "on":
            if not has_consent(s, shop.id, "insights"): s.add(Consent(shop_id=shop.id, scope="insights"))
            return T["ins_on"]
        if arg == "off":
            for c in s.scalars(select(Consent).where(Consent.shop_id == shop.id, Consent.scope == "insights", Consent.revoked_at.is_(None))): c.revoked_at = db.now()
            return T["ins_off"]
        return insights.digest(s, shop.id, datetime.now(PP).date())
    if cmd in ("/product", "/sell", "/restock", "/stock", "/link"): return stock_cmd(s, shop, cmd, arg)
    if cmd == "/today": return summary_msg(s, shop.id, datetime.now(PP).date())
    return T["agreed"]

def check_photo(s, uid: int, image: bytes, caption: str):
    """Returns (text, buttons)."""
    shop = s.scalar(select(Shop).where(Shop.owner_telegram_id == uid))
    if not shop: return T["noshop"], None
    if not has_consent(s, shop.id, "screenshots"): return T["need_shots"], None
    try: expected = to_minor(caption.split()[0]) if caption.strip() else None
    except ValueError: expected = None
    req = verify.verify(s, shop, image, expected); audit(s, shop.id, "verify", f"{req.id}:{req.verdict}:{req.rules_version}")
    return verify.message(req), [("✅ ពិតប្រាកដ", f"lbl:genuine:{req.id}"), ("❌ ក្លែងក្លាយ", f"lbl:fake:{req.id}")]

def check_receipt(s, uid: int, image: bytes):
    shop = s.scalar(select(Shop).where(Shop.owner_telegram_id == uid))
    if not shop: return T["noshop"], None
    if not has_consent(s, shop.id, "receipts"): return T["need_rcpt"], None
    exp, warn = receipts.process(s, shop, image); audit(s, shop.id, "receipt_scanned", str(exp.id))
    return receipts.card(exp, warn), [("✅ បញ្ជាក់", f"exp:ok:{exp.id}"), ("🗑 បោះបង់", f"exp:no:{exp.id}")]

def exp_action(s, uid: int, action: str, exp_id: int) -> str:
    shop = s.scalar(select(Shop).where(Shop.owner_telegram_id == uid))
    exp = shop and s.scalar(select(Expense).where(Expense.id == exp_id, Expense.shop_id == shop.id))
    if not exp or exp.status != "pending": return T["no_pending"]
    if action == "no": exp.status = "cancelled"; return T["cancelled"]
    err = receipts.confirm(s, exp)
    if err: return T["c_" + err]
    audit(s, shop.id, "expense_confirmed", str(exp.id)); return T["saved"]

def set_label(s, uid: int, label: str, req_id: int) -> str:
    shop = s.scalar(select(Shop).where(Shop.owner_telegram_id == uid))
    req = shop and s.scalar(select(VerificationRequest).where(VerificationRequest.id == req_id, VerificationRequest.shop_id == shop.id))
    if req and label in ("genuine", "fake"): req.label = label
    return T["label_ok"]

@app.post("/telegram")
async def telegram(req: Request, x_telegram_bot_api_secret_token: str = Header("")):
    if not TG_SECRET or not secrets.compare_digest(x_telegram_bot_api_secret_token, TG_SECRET):
        raise HTTPException(403)
    upd = await req.json()
    if cb := upd.get("callback_query"):
        try: kind, arg, rid = cb["data"].split(":"); rid = int(rid)
        except (ValueError, KeyError): return {"ok": True}
        with db.Session() as s:
            reply = exp_action(s, cb["from"]["id"], arg, rid) if kind == "exp" else set_label(s, cb["from"]["id"], arg, rid); s.commit()
        await tg_send(cb["message"]["chat"]["id"], reply)
        return {"ok": True}
    m = upd.get("message") or {}
    if not m.get("from"): return {"ok": True}
    chat, uid = m["chat"]["id"], m["from"]["id"]
    if m.get("photo"):
        img = await tg_download(m["photo"][-1]["file_id"])
        cap = m.get("caption", "")
        with db.Session() as s:
            if not img: text, buttons = T["bad"], None
            elif cap.strip().lower().startswith("/receipt"): text, buttons = check_receipt(s, uid, img)
            else: text, buttons = check_photo(s, uid, img, cap)
            s.commit()
        await tg_send(chat, text, buttons)
        return {"ok": True}
    if not m.get("text"): return {"ok": True}
    text = m["text"]
    with db.Session() as s:
        pdf = None
        if text.split()[0].split("@")[0].lower() == "/invoice":
            shop = s.scalar(select(Shop).where(Shop.owner_telegram_id == uid))
            sale = shop and s.scalar(select(Sale).where(Sale.shop_id == shop.id).order_by(Sale.created_at.desc(), Sale.id.desc()).limit(1))
            if sale:
                inv = invoice.get_or_create(s, shop.id, sale.id); pdf = (inv.number, invoice.render(s, shop, inv))
            reply = None if pdf else T["noinvoice"]
        else: reply = handle(s, uid, text)
        s.commit()
    if pdf: await tg_send_pdf(chat, pdf[0] + ".pdf", pdf[1])
    else: await tg_send(chat, reply)
    return {"ok": True}

app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "..", "static"), html=True))
