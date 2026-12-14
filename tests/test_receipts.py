import os, tempfile, io
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "r.db"))
from datetime import date, datetime, timedelta, timezone
from PIL import Image, ImageDraw
from app import db, receipts
from app.main import handle, exp_action, check_receipt, T
from app.db import Shop, Sale, Expense, PP

TODAY = date(2026, 12, 14)

def png(seed, flat=False):
    im = Image.new("RGB", (200, 200), (255, 255, 255)); d = ImageDraw.Draw(im)
    if not flat:
        for i in range(8): d.rectangle([seed * (i + 3) % 150, i * 22, seed * (i + 3) % 150 + 40, i * 22 + 15 + seed % 7 * 3], fill=(i * 30, seed % 255, 40))
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()

def test_parse_english_and_khmer():
    f = receipts.parse("Sokha Wholesale\nDate: 10/12/2026\nMilk 2 x 1,000\nTOTAL 25,500 KHR", TODAY)
    assert (f["supplier"], f["date"], f["total"], f["currency"], f["total_conf"]) == ("Sokha Wholesale", "2026-12-10", 2550000, "KHR", "ok")
    k = receipts.parse("ហាងសុខា\nកាលបរិច្ឆេទ ១០/១២/២០២៦\nសរុប ១២,៥០០ ៛", TODAY)
    assert k["date"] == "2026-12-10" and k["total"] == 1250000
    assert "date" not in receipts.parse("Shop\n01/01/2031\nTotal 5", TODAY)  # future date rejected
    assert receipts.parse("Shop\nTotal $2.50", TODAY)["currency"] == "USD"
    assert receipts.parse("Shop\n5,000 and 9,000", TODAY)["total_conf"] == "low"  # no keyword

def test_quality():
    assert receipts.quality(Image.new("RGB", (100, 100), (10, 10, 10))) == "dark"
    assert receipts.quality(Image.open(io.BytesIO(png(1, flat=True)))) == "blurry"
    assert receipts.quality(Image.open(io.BytesIO(png(5)))) is None

def test_flow_dup_edit_profit():
    db.init()
    with db.Session() as s:
        handle(s, 31, "/start Cafe"); handle(s, 31, "/agree"); s.commit()
        sh = s.query(Shop).filter(Shop.owner_telegram_id == 31).one()
        assert T["need_rcpt"] == check_receipt(s, 31, png(5))[0]
        handle(s, 31, "/agreereceipts"); s.commit()
        ocr = lambda img: "Sokha Wholesale\n10/12/2026\nTotal 25,500"
        exp, warn = receipts.process(s, sh, png(5), ocr, TODAY); assert warn == [] and exp.status == "pending"
        assert "25,500" in receipts.card(exp, warn)
        assert exp_action(s, 31, "ok", exp.id) == T["saved"]; s.commit()
        assert exp_action(s, 31, "ok", exp.id) == T["no_pending"]
        e2, w2 = receipts.process(s, sh, png(5), ocr, TODAY); assert "dup" in w2  # same image + same supplier/date/total
        assert exp_action(s, 31, "ok", e2.id) == T["c_dup"]
        e3, w3 = receipts.process(s, sh, png(90), lambda i: "Blurry Shop", TODAY); assert {"no_total", "no_date"} <= set(w3)
        assert exp_action(s, 31, "ok", e3.id) == T["c_no_total"]
        assert "7,000" in handle(s, 31, "/edit total 7000"); assert handle(s, 31, "/edit total abc") == T["bad"]
        handle(s, 31, "/edit category rent")
        assert exp_action(s, 31, "ok", e3.id) == T["saved"]; s.commit()
        assert len(__import__("json").loads(s.get(Expense, e3.id).edits)) == 2  # audit trail of corrections
        now = datetime.now(PP); s.add(Sale(shop_id=sh.id, amount=10000000, currency="KHR", method="cash", created_at=now.astimezone(timezone.utc))); s.commit()
        e3.date = now.date(); s.commit()
        p = receipts.profit(s, sh.id, now.date())
        assert p["today"]["KHR"] == [10000000, 700000] and "93,000" in receipts.profit_text(p)
