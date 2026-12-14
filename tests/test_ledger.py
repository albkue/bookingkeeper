import os, tempfile
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["TELEGRAM_WEBHOOK_SECRET"] = "sek"
from fastapi.testclient import TestClient
from app.main import app, handle
from app import db

def test_flow():
    db.init()
    with db.Session() as s:
        handle(s, 1, "/start Cafe"); s.commit()
        assert "agree" in handle(s, 1, "/cash 5000")  # no consent yet -> asks /agree
        handle(s, 1, "/agree"); s.commit()
        assert "5,000" in handle(s, 1, "/cash 5000"); handle(s, 1, "/cash 2.5 USD"); s.commit()
        key = handle(s, 1, "/key").split(": ")[1]; s.commit()
    with db.Session() as s:
        assert "ស្តុក 10" in handle(s, 1, "/product Iced Coffee 4000 10 8"); s.commit()
        r = handle(s, 1, "/sell iced coffee 3"); assert "12,000" in r and "⚠" in r  # 7 left <= 8
        assert "មិនគ្រប់" in handle(s, 1, "/sell iced coffee 99")
        assert "ស្តុក 17" in handle(s, 1, "/restock iced coffee 10"); s.commit()
        assert "iced coffee: 17" in handle(s, 1, "/stock")
    c = TestClient(app); H = {"Authorization": "Bearer " + key}
    p = {"external_ref": "TX1", "amount": "10000"}
    assert c.get("/stock", headers=H).json() == [{"name": "iced coffee", "qty": 17, "low": False}]
    with db.Session() as s:
        handle(s, 1, "/product tea 1000 2 5"); s.commit()
        assert "tea នៅសល់ 2" in handle(s, 1, "/today")  # low-stock line in summary
    assert c.post("/ingest", json=p, headers=H).json() == {"duplicate": False}
    assert c.post("/ingest", json=p, headers=H).json() == {"duplicate": True}  # replay -> one sale
    with db.Session() as s:
        assert "10000 KHR".replace("10000","10,000") in handle(s, 1, "/link iced coffee 2")  # 17 -> 15
        assert handle(s, 1, "/link iced coffee 1") == "គ្មានការទូទាត់ KHQR ដែលមិនទាន់ភ្ជាប់ទំនិញ"; s.commit()
    assert c.get("/stock", headers=H).json()[0]["qty"] == 15
    sm = c.get("/summary", headers=H).json()
    assert sm["count"] == 4 and sm["totals"]["KHR"] == 2700000 and sm["totals"]["USD"] == 250
    assert c.post("/ingest", json=p).status_code == 401
    assert c.post("/telegram", json={}).status_code == 403
    assert "TX1" not in c.get("/export.csv", headers=H).text and "cash" in c.get("/export.csv", headers=H).text
    with db.Session() as s:
        sid = s.query(db.Sale).filter_by(method="khqr").first().id
    r = c.get(f"/invoice/{sid}.pdf", headers=H)
    assert r.content[:4] == b"%PDF" and "INV-00001" in r.headers["content-disposition"]
    assert c.get(f"/invoice/{sid}.pdf", headers=H).headers["content-disposition"] == r.headers["content-disposition"]  # stable number
    assert c.get("/invoice/9999.pdf", headers=H).status_code == 404
    with db.Session() as s:
        handle(s, 1, "/delete"); assert "លុប" in handle(s, 1, "/delete"); s.commit()
    assert c.get("/summary", headers=H).status_code == 401
