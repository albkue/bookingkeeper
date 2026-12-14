import glob, os
from fpdf import FPDF
from sqlalchemy import select, func
from .db import Invoice, Sale, SaleItem, Product, PP

def _font() -> str:
    for p in [os.getenv("FONT_PATH", ""), "C:/Windows/Fonts/KhmerUI.ttf",
              *glob.glob("/usr/share/fonts/**/Khmer*.ttf", recursive=True)]:
        if p and os.path.exists(p): return p
    raise RuntimeError("No Khmer font found; set FONT_PATH to a Khmer-capable .ttf")

def _money(minor: int, cur: str) -> str:
    return f"{minor/100:,.2f}" if cur == "USD" else f"{minor//100:,}"

def get_or_create(s, shop_id: int, sale_id: int) -> Invoice | None:
    sale = s.scalar(select(Sale).where(Sale.id == sale_id, Sale.shop_id == shop_id))
    if not sale: return None
    inv = s.scalar(select(Invoice).where(Invoice.sale_id == sale_id))
    if not inv:  # ponytail: count+1 can race under concurrent requests; unique constraint rejects, retry if it matters
        n = s.scalar(select(func.count()).select_from(Invoice).where(Invoice.shop_id == shop_id)) + 1
        inv = Invoice(shop_id=shop_id, sale_id=sale_id, number=f"INV-{n:05d}"); s.add(inv); s.flush()
    return inv

def render(s, shop, inv: Invoice) -> bytes:
    sale = s.get(Sale, inv.sale_id)
    items = s.execute(select(Product.name, SaleItem.qty, SaleItem.price).join(
        Product, Product.id == SaleItem.product_id).where(SaleItem.sale_id == sale.id)).all()
    rows = [(n, q, pr) for n, q, pr in items] or [("ការលក់ / Sale", 1, sale.amount)]
    pdf = FPDF(); pdf.add_page(); pdf.set_text_shaping(True)
    pdf.add_font("kh", fname=_font()); pdf.set_font("kh", size=12)
    pdf.set_font_size(20); pdf.cell(0, 12, shop.name, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font_size(12)
    pdf.cell(0, 8, f"វិក្កយបត្រ / Invoice {inv.number}", new_x="LMARGIN", new_y="NEXT")
    when = sale.created_at.replace(tzinfo=sale.created_at.tzinfo or __import__("datetime").timezone.utc).astimezone(PP)
    pdf.cell(0, 8, f"{when:%Y-%m-%d %H:%M} · {'KHQR' if sale.method == 'khqr' else 'សាច់ប្រាក់ / Cash'}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    with pdf.table(col_widths=(70, 40, 40, 40), text_align=("LEFT", "RIGHT", "RIGHT", "RIGHT"), first_row_as_headings=False) as t:
        r = t.row()
        for h in ("ទំនិញ / Item", "ចំនួន / Qty", "តម្លៃ / Price", "សរុប / Total"): r.cell(h)
        for name, q, pr in rows:
            r = t.row(); r.cell(name); r.cell(str(q)); r.cell(_money(pr, "KHR" if items else sale.currency))
            r.cell(_money(pr * q, "KHR" if items else sale.currency))
    pdf.ln(4); pdf.set_font_size(14)
    pdf.cell(0, 10, f"សរុប / Total: {_money(sale.amount, sale.currency)} {sale.currency}", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font_size(9); pdf.ln(6)
    pdf.multi_cell(0, 5, "មិនមែនជាវិក្កយបត្រពន្ធ ហើយមិនមែនជាសេវាទូទាត់ទេ។ / Not a tax invoice; not a payment service.")
    return bytes(pdf.output())
