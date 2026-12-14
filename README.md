# KhmerBooks MVP
FastAPI + Telegram bot. Records sales (KHQR via `/ingest`, cash via `/cash`), dedupes by DB unique constraint, daily Khmer summary at 20:00 Phnom Penh, CSV export, consent log, shop deletion. Never touches money.

Run: `pip install -r requirements.txt && uvicorn app.main:app` (SQLite) or `docker compose up` (Postgres; copy `.env.example` to `.env`).
Test: `python -m pytest`.
Webhook: `https://api.telegram.org/bot<TOKEN>/setWebhook?url=<HTTPS_URL>/telegram&secret_token=<WEBHOOK_SECRET>`.
Bot: `/start name`, `/agree`, `/product name price qty [low]`, `/sell name qty`, `/restock name qty`, `/link name qty` (attach latest KHQR payment to a product, subtract stock), `/stock`, `/invoice` (PDF of latest sale; also `GET /invoice/{sale_id}.pdf`), `/cash 5000 [USD]`, `/today`, `/key`, `/delete` (twice). Dashboard at `/` (paste `/key` code).
Ingest: `POST /ingest` with `Authorization: Bearer <key>`, body `{external_ref, amount, currency, source}`. Replays return `{"duplicate": true}`.

Skipped (add when needed): Redis/Streams (DB constraint dedupes), tax report, staff roles, JWT login (shop key used), soft-delete window.

## Fraud check (upgrade 1)
`/agreeshots` once, then send a payment screenshot (caption = expected amount, optional). Verdict: ✅ verified / 🟡 review / 🔴 could not verify, with Khmer reasons; owner taps ពិតប្រាកដ/ក្លែងក្លាយ to store a label. Checks: matching payment event (by ref, or amount within 30 min), event already claimed, amount mismatch, image reused (pHash, across shops). Advisory only. Raw images are never stored, only pHash + extracted fields.
OCR needs the Tesseract binary (Dockerfile installs it with Khmer data). Without it the check degrades to the caption amount plus event match. Not built yet: forensics score, anomaly model, recipient check, fraud dashboard, retraining, pHash index.

## Forecasting and insights (upgrade 2)
`/insights` = digest now; `/insights on|off` = weekly digest (Sundays, after the daily summary). `GET /forecast` = 7-day JSON.
Model `dow4-baseline-v1`: mean of the same weekday over the last 4 weeks, 80% range from backtest residuals, "low confidence" under 28 days of history. Also: stock-out day per product (14-day unit rate, needs 3+ sale days), slow movers (no sale in 14 days), top sellers with week-on-week change, anomaly line in the daily summary (today outside the range, 28+ days history). `/forecast` also returns WAPE of model vs naive same-day-last-week from a 28-day backtest.
Tests use synthetic data to check the pipeline only. Not built: Prophet/LightGBM, reorder suggestions, holiday calendar, USD forecast, insight feedback buttons, forecast logging table, dashboard charts, cross-shop model.

## Receipt scanning and profit (upgrade 3)
`/agreereceipts` once, then send a photo with caption `/receipt` (no caption = payment-screenshot check). Bot replies with a Khmer confirmation card (⚠ marks low-confidence or missing fields, plus blurry/dark photo warnings) and ✅ បញ្ជាក់ / 🗑 បោះបង់ buttons. Fix fields with `/edit total 12000 [USD]`, `/edit date 2026-12-10`, `/edit supplier NAME`, `/edit category stock|rent|utilities|transport|other`; corrections are kept as an audit trail. Nothing is saved as an expense until Confirm. Duplicates (same image, or same supplier+date+total) are refused. `/profit` = sales minus confirmed expenses, today and this month, per currency. Khmer numerals and dd/mm/yyyy dates are parsed.
Needs the Tesseract binary for OCR (see above). Not built: line items and stock matching, learning supplier names from corrections, encrypted image storage (images are not stored at all), PDF input, handwriting, expense CSV/tax report, deskew/crop, OCR engine benchmark.
