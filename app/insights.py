"""Forecasts + insights. Advice only, always with a range and a confidence label.
ponytail: pure-python baselines (4-week same-weekday mean), KHR revenue only. Add Prophet/LightGBM only if a backtest says they beat this."""
import math, statistics
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from sqlalchemy import select, func
from .db import Sale, SaleItem, Product, PP

MODEL = "dow4-baseline-v1"
Z80 = 1.28  # 80% interval
WD = ["ច័ន្ទ", "អង្គារ", "ពុធ", "ព្រហស្បតិ៍", "សុក្រ", "សៅរ៍", "អាទិត្យ"]  # Mon..Sun

def _local_day(dt: datetime) -> date:
    return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).astimezone(PP).date()

def _start(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, tzinfo=PP).astimezone(timezone.utc)

def daily_revenue(s, shop_id: int, today: date, days: int = 70):
    first = s.scalar(select(func.min(Sale.created_at)).where(Sale.shop_id == shop_id))
    if first is None: return {}, None
    rev = defaultdict(int)
    for amt, at in s.execute(select(Sale.amount, Sale.created_at).where(
            Sale.shop_id == shop_id, Sale.currency == "KHR", Sale.created_at >= _start(today - timedelta(days=days)))):
        rev[_local_day(at)] += amt
    return rev, _local_day(first)

def predict(rev, first: date, d: date):
    vals = [rev.get(d - timedelta(days=7 * k), 0) for k in range(1, 5) if d - timedelta(days=7 * k) >= first]
    return sum(vals) / len(vals) if vals else None

def wape(pairs):
    tot = sum(a for a, _ in pairs)
    return sum(abs(a - p) for a, p in pairs) / tot if tot else None

def backtest(rev, first: date, today: date, n: int = 28):
    """Past n days, strictly before today: (actual, model_pred, naive_pred)."""
    out = []
    for i in range(1, n + 1):
        t = today - timedelta(days=i)
        p = predict(rev, first, t)
        if p is not None and t - timedelta(days=7) >= first: out.append((rev.get(t, 0), p, rev.get(t - timedelta(days=7), 0)))
    return out

def _sigma(bt, yhat):
    res = [a - p for a, p, _ in bt]
    return statistics.pstdev(res) if len(res) >= 7 else 0.5 * yhat

def forecast(s, shop_id: int, today: date) -> dict:
    rev, first = daily_revenue(s, shop_id, today)
    if first is None: return {"days": [], "confidence": "none", "history_days": 0}
    hist = (today - first).days + 1
    bt = backtest(rev, first, today)
    days = []
    for i in range(1, 8):
        d = today + timedelta(days=i); y = predict(rev, first, d)
        if y is None: continue
        sg = _sigma(bt, y)
        days.append({"date": d.isoformat(), "yhat": round(y), "lo": round(max(0, y - Z80 * sg)), "hi": round(y + Z80 * sg)})
    return {"model": MODEL, "days": days, "history_days": hist, "confidence": "ok" if hist >= 28 else "low",
            "wape_model": wape([(a, p) for a, p, _ in bt]), "wape_naive": wape([(a, n) for a, _, n in bt])}

def anomaly(s, shop_id: int, today: date):
    rev, first = daily_revenue(s, shop_id, today)
    if first is None or (today - first).days + 1 < 28: return None
    y = predict(rev, first, today)
    if y is None: return None
    sg = _sigma(backtest(rev, first, today), y); a = rev.get(today, 0)
    if a < y - Z80 * sg: return "low"
    if a > y + Z80 * sg: return "high"

def product_stats(s, shop_id: int, today: date):
    """Per product: units/day over last 14 days, distinct sale days, units this/prev 7 days."""
    prods = {p.id: p for p in s.scalars(select(Product).where(Product.shop_id == shop_id))}
    units = defaultdict(lambda: defaultdict(int))
    for pid, q, at in s.execute(select(SaleItem.product_id, SaleItem.qty, Sale.created_at).join(Sale, Sale.id == SaleItem.sale_id).where(
            Sale.shop_id == shop_id, Sale.created_at >= _start(today - timedelta(days=14)))):
        units[pid][_local_day(at)] += q
    return prods, units

def _wd(d: date) -> str: return WD[d.weekday()]
def _k(n: int) -> str: return f"{n:,}"

def stockouts(s, shop_id: int, today: date):
    prods, units = product_stats(s, shop_id, today); out = []
    for pid, p in prods.items():
        u = units.get(pid, {})
        if len(u) < 3 or p.stock_qty <= 0: continue  # too little history to say anything
        rate = sum(u.values()) / 14
        left = p.stock_qty / rate
        if left <= 14: out.append((p.name, p.stock_qty, today + timedelta(days=int(left))))
    return sorted(out, key=lambda x: x[2])

def digest(s, shop_id: int, today: date) -> str:
    f = forecast(s, shop_id, today); lines = []
    if f["days"]:
        tot = sum(d["yhat"] for d in f["days"]) // 100
        best = max(f["days"], key=lambda d: d["yhat"])
        bd = date.fromisoformat(best["date"])
        lines.append(f"📈 ប៉ាន់ស្មានការលក់ ៧ថ្ងៃខាងមុខ: ប្រហែល {_k(tot)} KHR\n   ថ្ងៃលក់ច្រើនបំផុត: {_wd(bd)} ~{_k(best['yhat'] // 100)} KHR (ចន្លោះ {_k(best['lo'] // 100)}–{_k(best['hi'] // 100)})")
        if f["confidence"] == "low": lines.append("   ⚠ ទិន្នន័យតិច — ទុកចិត្តទាប")
    for name, qty, day in stockouts(s, shop_id, today):
        lines.append(f"📦 {name} ប្រហែលនឹងអស់នៅថ្ងៃ{_wd(day)} (នៅសល់ {qty})")
    prods, units = product_stats(s, shop_id, today)
    slow = [p.name for pid, p in prods.items() if p.stock_qty > 0 and not units.get(pid)]
    if slow: lines.append("🐌 មិនលក់ក្នុង ១៤ថ្ងៃ: " + ", ".join(sorted(slow)))
    wk = {pid: (sum(q for d, q in u.items() if d > today - timedelta(days=7)), sum(q for d, q in u.items() if d <= today - timedelta(days=7))) for pid, u in units.items()}
    top = sorted(((a, b, pid) for pid, (a, b) in wk.items() if a), reverse=True)[:3]
    for a, b, pid in top:
        lines.append(f"⭐ {prods[pid].name}: លក់ {a} ក្នុង ៧ថ្ងៃ" + (f" ({(a - b) * 100 // b:+d}%)" if b else ""))
    return ("\n".join(lines) or "មិនទាន់មានទិន្នន័យគ្រប់គ្រាន់") + "\n(ជាការប៉ាន់ស្មាន មិនមែនការធានា)"

def anomaly_text(s, shop_id: int, today: date) -> str:
    return {"low": "⚠ ការលក់ថ្ងៃនេះទាបជាងធម្មតាច្រើន", "high": "📈 ការលក់ថ្ងៃនេះខ្ពស់ជាងធម្មតាច្រើន"}.get(anomaly(s, shop_id, today), "")
