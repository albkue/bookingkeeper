import os, tempfile, io
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "v.db"))
from PIL import Image, ImageDraw
from app import db
from app.main import handle, record_payment, check_photo, set_label
from app.verify import parse_fields, verify
from app.db import Shop, VerificationRequest

def png(seed):
    im = Image.new("RGB", (200, 200), "white"); d = ImageDraw.Draw(im)
    for i in range(6): d.rectangle([seed * (i + 3) % 150, i * 25, seed * (i + 3) % 150 + 40, i * 25 + 20 + seed % 7 * 3], fill=(i * 40, seed % 255, 90))
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()

def test_parse():
    assert parse_fields("Amount: 12,500 KHR\nTrx ID: 123456789") == {"currency": "KHR", "amount": 1250000, "reference": "123456789"}
    assert parse_fields("Paid $2.50 Ref: AB12CD34")["amount"] == 250

def test_verdicts():
    db.init()
    with db.Session() as s:
        for uid in (11, 12):
            handle(s, uid, "/start S%d" % uid); handle(s, uid, "/agree"); handle(s, uid, "/agreeshots")
        s.commit()
        a, b = s.query(Shop).filter(Shop.owner_telegram_id == 11).one(), s.query(Shop).filter(Shop.owner_telegram_id == 12).one()
        record_payment(s, a, "bank", "REF111111", 500000, "KHR"); s.commit()
        fake = lambda txt: (lambda img: txt)
        r1 = verify(s, a, png(5), None, fake("5,000 KHR Ref: REF111111")); assert r1.verdict == "verified"
        r2 = verify(s, b, png(5), None, fake("5,000 KHR")); assert r2.verdict == "suspicious" and "dup_image" in r2.reasons  # reused across shops
        r3 = verify(s, a, png(77), None, fake("5,000 KHR Ref: REF111111")); assert r3.verdict == "suspicious" and "event_used" in r3.reasons
        r4 = verify(s, a, png(150), 900000, fake("9,000 KHR")); assert r4.verdict == "review"  # no matching event yet
        record_payment(s, a, "bank", "REF222222", 700000, "KHR")
        r5 = verify(s, a, png(201), 600000, fake("7,000 KHR Ref: REF222222")); assert r5.verdict == "suspicious" and "amount_mismatch" in r5.reasons
        r6 = verify(s, a, png(33), None, lambda i: None); assert r6.verdict == "review" and "unreadable" in r6.reasons  # OCR unavailable degrades
        set_label(s, 11, "fake", r5.id); s.commit()
        assert s.get(VerificationRequest, r5.id).label == "fake"
        set_label(s, 12, "genuine", r5.id); s.commit()  # other shop cannot label it
        assert s.get(VerificationRequest, r5.id).label == "fake"
