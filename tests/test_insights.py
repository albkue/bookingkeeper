import os, tempfile, random
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "i.db"))
from datetime import datetime, timedelta, timezone
from app import db, insights
from app.main import handle
from app.db import Sale, SaleItem, Product, Shop, PP

TODAY = datetime(2026, 12, 14, tzinfo=PP).date()  # a Monday

def at(day, hour=10): return datetime(day.year, day.month, day.day, hour, tzinfo=PP).astimezone(timezone.utc)

def seed(s, uid, name):  # SYNTHETIC data for pipeline tests only; says nothing about real accuracy
    handle(s, uid, f"/start {name}"); handle(s, uid, "/agree"); s.commit()
    return s.query(Shop).filter(Shop.owner_telegram_id == uid).one()

def test_forecast_stockout_slow_anomaly():
    db.init(); rnd = random.Random(1)
    with db.Session() as s:
        sh = seed(s, 21, "Cafe")
        cof = Product(shop_id=sh.id, name="coffee", price=400000, stock_qty=12, low_stock_threshold=2)
        dust = Product(shop_id=sh.id, name="dust", price=100000, stock_qty=9, low_stock_threshold=2); s.add_all([cof, dust]); s.flush()
        for i in range(1, 50):  # 49 days of history, Saturdays busy; today (Mon) left empty
            d = TODAY - timedelta(days=i); base = 800000 if d.weekday() == 5 else 300000
            sale = Sale(shop_id=sh.id, amount=base + rnd.randint(-20000, 20000), currency="KHR", method="cash", created_at=at(d)); s.add(sale); s.flush()
            if i <= 14: s.add(SaleItem(sale_id=sale.id, product_id=cof.id, qty=2, price=cof.price))  # 2/day -> 28 units/14d
        s.commit()
        f = insights.forecast(s, sh.id, TODAY)
        sat = next(x for x in f["days"] if x["date"] == "2026-12-19")
        assert f["confidence"] == "ok" and abs(sat["yhat"] - 800000) < 30000 and sat["lo"] < sat["yhat"] < sat["hi"]
        assert f["wape_model"] is not None and f["wape_naive"] is not None
        so = insights.stockouts(s, sh.id, TODAY)
        assert so == [("coffee", 12, TODAY + timedelta(days=6))]  # 12 units / 2 per day
        txt = insights.digest(s, sh.id, TODAY)
        assert "coffee" in txt and "dust" in txt and "ប៉ាន់ស្មាន" in txt
        assert insights.anomaly(s, sh.id, TODAY) == "low"  # Monday expected ~300k, actual 0
        s.add(Sale(shop_id=sh.id, amount=300000, currency="KHR", method="cash", created_at=at(TODAY))); s.commit()
        assert insights.anomaly(s, sh.id, TODAY) is None

def test_cold_start_and_toggle():
    db.init()
    with db.Session() as s:
        sh = seed(s, 22, "New")
        assert insights.forecast(s, sh.id, TODAY)["days"] == []  # no history -> nothing invented
        s.add(Sale(shop_id=sh.id, amount=100000, currency="KHR", method="cash", created_at=at(TODAY - timedelta(days=7)))); s.commit()
        assert insights.forecast(s, sh.id, TODAY)["confidence"] == "low"
        assert "មិនទាន់" in handle(s, 22, "/insights") or "ប៉ាន់ស្មាន" in handle(s, 22, "/insights")
        handle(s, 22, "/insights on"); s.commit()
        from app.main import has_consent
        assert has_consent(s, sh.id, "insights")
        handle(s, 22, "/insights off"); s.commit()
        assert not has_consent(s, sh.id, "insights")
