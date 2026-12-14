"""Screenshot verification. Advisory only: a screenshot never proves payment, a matching payment event does."""
import io, json, re
from datetime import timedelta
from sqlalchemy import select
from .db import VerificationRequest, PaymentEvent, now

RULES = "r1"
WINDOW = timedelta(minutes=30)
PHASH_MAX_DIST = 4

REASONS = {  # neutral Khmer wording: "could not verify", never accusing a person
    "event_match": "ត្រូវនឹងការទូទាត់ដែលបានទទួល",
    "dup_image": "រូបភាពនេះត្រូវបានប្រើពីមុនរួចហើយ",
    "event_used": "ការទូទាត់នេះត្រូវបានប្រើបញ្ជាក់រួចហើយ",
    "amount_mismatch": "ចំនួនទឹកប្រាក់មិនត្រូវគ្នា",
    "no_event": "មិនទាន់ឃើញការទូទាត់ត្រូវគ្នា សូមរង់ចាំ ឬពិនិត្យក្នុងកម្មវិធីធនាគារ",
    "unreadable": "មិនអាចអានរូបភាពបាន សូមវាយចំនួនទឹកប្រាក់ក្នុងចំណងជើង",
}
VERDICT_KM = {"verified": "✅ ផ្ទៀងផ្ទាត់ហើយ", "review": "🟡 ត្រូវពិនិត្យ", "suspicious": "🔴 មិនអាចផ្ទៀងផ្ទាត់បាន"}

_AMT = re.compile(r"(USD|KHR|\$|៛)\s*([\d,]+(?:\.\d+)?)|([\d,]+(?:\.\d+)?)\s*(USD|KHR|\$|៛)", re.I)
_REF = re.compile(r"(?:ref(?:erence)?|trx|trans(?:action)?)\.?\s*(?:id|no)?\s*[:#]?\s*([A-Za-z0-9]{6,})", re.I)

def parse_fields(text: str) -> dict:
    out = {}
    if m := _AMT.search(text):
        cur, num = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        out["currency"] = "USD" if cur.upper() in ("USD", "$") else "KHR"
        out["amount"] = int(round(float(num.replace(",", "")) * 100))
    if m := _REF.search(text): out["reference"] = m.group(1)
    return out

def ocr(img) -> str | None:
    try:
        import pytesseract
        try: return pytesseract.image_to_string(img, lang="khm+eng")
        except pytesseract.TesseractError: return pytesseract.image_to_string(img)  # Khmer data missing
    except Exception:  # binary missing etc. -> caller degrades to manual amount
        return None

def phash_of(img) -> str:
    import imagehash
    return str(imagehash.phash(img))

def _near(a: str, b: str) -> bool:
    return bin(int(a, 16) ^ int(b, 16)).count("1") <= PHASH_MAX_DIST

def verify(s, shop, image: bytes, expected: int | None = None, ocr_fn=ocr) -> VerificationRequest:
    from PIL import Image
    reasons, fields, ph = [], {}, None
    try:
        img = Image.open(io.BytesIO(image)); img.load()
        ph = phash_of(img); fields = parse_fields(ocr_fn(img) or "")
    except Exception: pass
    if not fields: reasons.append("unreadable")
    amount = fields.get("amount", expected); cur = fields.get("currency", "KHR"); ref = fields.get("reference")
    suspicious = False

    # ponytail: linear scan over all hashes; move to a BK-tree / pgvector past ~100k rows
    if ph and any(_near(ph, h) for h in s.scalars(select(VerificationRequest.phash).where(VerificationRequest.phash.is_not(None)))):
        reasons.append("dup_image"); suspicious = True
    if expected is not None and fields.get("amount") is not None and fields["amount"] != expected:
        reasons.append("amount_mismatch"); suspicious = True

    q = select(PaymentEvent).where(PaymentEvent.shop_id == shop.id)
    ev = None
    if ref: ev = s.scalar(q.where(PaymentEvent.external_ref == ref))
    if not ev and amount:
        ev = s.scalar(q.where(PaymentEvent.amount == amount, PaymentEvent.currency == cur,
                              PaymentEvent.received_at >= now() - WINDOW).order_by(PaymentEvent.received_at.desc()).limit(1))
    if ev and fields.get("amount") is not None and (ev.amount, ev.currency) != (fields["amount"], cur):
        reasons.append("amount_mismatch"); suspicious = True
    if ev and s.scalar(select(VerificationRequest.id).where(VerificationRequest.matched_event_id == ev.id,
                                                             VerificationRequest.verdict == "verified")):
        reasons.append("event_used"); suspicious = True
    if ev and not suspicious: reasons.append("event_match")
    elif not ev: reasons.append("no_event")

    verdict = "suspicious" if suspicious else "verified" if ev else "review"
    req = VerificationRequest(shop_id=shop.id, phash=ph, amount=amount, currency=cur, reference=ref, verdict=verdict,
                              reasons=json.dumps(reasons), matched_event_id=ev.id if ev else None, rules_version=RULES)
    s.add(req); s.flush()
    return req

def message(req: VerificationRequest) -> str:
    rs = "\n".join("• " + REASONS[r] for r in json.loads(req.reasons))
    return f"{VERDICT_KM[req.verdict]}\n{rs}\n(ជាយោបល់ប៉ុណ្ណោះ — មានតែការទូទាត់ដែលត្រូវគ្នាក្នុងប្រព័ន្ធទើបបញ្ជាក់បាន)"
