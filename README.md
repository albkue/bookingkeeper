# KhmerBooks MVP
FastAPI + Telegram bot. Records sales (KHQR via `/ingest`, cash via `/cash`), dedupes by DB unique constraint, daily Khmer summary at 20:00 Phnom Penh, CSV export, consent log, shop deletion. Never touches money.

Run: `pip install -r requirements.txt && uvicorn app.main:app` (SQLite) or `docker compose up` (Postgres; copy `.env.example` to `.env`).
Test: `python -m pytest`.
Webhook: `https://api.telegram.org/bot<TOKEN>/setWebhook?url=<HTTPS_URL>/telegram&secret_token=<WEBHOOK_SECRET>`.
Bot: `/start name`, `/agree`, `/product name price qty [low]`, `/sell name qty`, `/restock name qty`, `/link name qty` (attach latest KHQR payment to a product, subtract stock), `/stock`, `/invoice` (PDF of latest sale; also `GET /invoice/{sale_id}.pdf`), `/cash 5000 [USD]`, `/today`, `/key`, `/delete` (twice). Dashboard at `/` (paste `/key` code).
Ingest: `POST /ingest` with `Authorization: Bearer <key>`, body `{external_ref, amount, currency, source}`. Replays return `{"duplicate": true}`.

Skipped (add when needed): Redis/Streams (DB constraint dedupes), tax report, staff roles, JWT login (shop key used), soft-delete window.
