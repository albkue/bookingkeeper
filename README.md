# KhmerBooks

A Khmer-language Telegram bot and small web dashboard that gives small Cambodian shops a bookkeeping assistant: it records sales (KHQR payments and cash), tracks stock, sends a daily summary, issues invoices, checks payment screenshots, forecasts demand and scans expense receipts.

This is a student project and pitch prototype. It is not legal, tax or accounting advice. Review the legal points with a Cambodian lawyer before pitching.

## 1. Project context

**Problem.** Over 4.5 million merchants accept KHQR, yet small shops (cafes, grocery stalls, boutiques, Facebook/Telegram sellers with fewer than 10 staff) still track sales, stock and expenses by hand or in chat apps.

**Solution.** The owner talks to a Telegram bot in Khmer. The bot records each sale, warns about low stock, sends a daily summary, and (with the upgrades) verifies payment screenshots, forecasts demand and reads supplier receipts.

**Design principles**

- **Read-only for money.** The system records payments; it never receives, holds, moves or settles funds. This keeps it outside payment-service licensing (NBC Prakas B14-017-161).
- **Advice, not orders.** Fraud verdicts, forecasts and receipt extractions are suggestions. The owner decides and confirms.
- **Minimum data.** Only amounts, times, reference IDs and extracted fields are stored. Screenshots and receipt photos are never stored, only a perceptual hash and the extracted values.
- **Idempotent.** A duplicate payment event can never create a duplicate sale (database unique constraint).
- **Consent first.** Every data use has its own recorded consent scope.
- **Khmer first.** Bot messages, invoices and reports are in Khmer. UTF-8 end to end.

**Source documents** (in `Downloads`, not in this repo): the Project Document, the Tech Stack and Architecture Document, and Upgrades 1 to 3 (fraud detection, forecasting and insights, receipt OCR).

## 2. Architecture

A modular monolith in one FastAPI process. Modules are plain Python files; split into services only when load or team size demands it.

```mermaid
flowchart TD
    TG["Merchant<br/>(Telegram)"]
    WEB["Merchant<br/>(browser dashboard)"]
    TGAPI["Telegram API<br/>sendMessage / sendDocument"]

    subgraph APP["FastAPI app (one process, app/)"]
        direction TB
        HOOK["POST /telegram<br/>secret header check"]
        REST["REST + static dashboard<br/>/ingest /summary /stock /forecast<br/>/invoice/id.pdf /export.csv"]
        MAIN["main.py<br/>bot commands, ledger, consent"]
        VER["verify.py<br/>screenshot fraud check"]
        INS["insights.py<br/>forecast, stock-out, anomaly, digest"]
        REC["receipts.py<br/>receipt OCR, expenses, profit"]
        INV["invoice.py<br/>Khmer PDF"]
        LOOP["Background loop<br/>daily summary (SUMMARY_HOUR, UTC+7)<br/>weekly digest (Sunday)"]
        OCR["Tesseract OCR<br/>(khm + eng)"]
    end

    DB[("SQLAlchemy<br/>SQLite dev / PostgreSQL Docker")]

    TG -->|webhook| HOOK
    WEB -->|Bearer key| REST
    HOOK --> MAIN
    REST --> MAIN
    MAIN --> VER
    MAIN --> INS
    MAIN --> REC
    MAIN --> INV
    VER --> OCR
    REC --> OCR
    MAIN --> DB
    VER --> DB
    INS --> DB
    REC --> DB
    INV --> DB
    LOOP --> INS
    LOOP --> MAIN
    MAIN -->|replies, PDFs| TGAPI
    LOOP -->|summaries| TGAPI
    TGAPI --> TG
```

Payment to sale, the core flow:

```mermaid
sequenceDiagram
    participant S as Payment source
    participant API as POST /ingest
    participant L as Ledger (main.py)
    participant DB as Database
    participant B as Telegram bot
    S->>API: external_ref, amount, currency
    API->>L: check shop and consent
    L->>DB: insert payment_event + sale (unique shop, source, ref)
    alt duplicate
        DB-->>L: constraint violation
        L-->>API: duplicate = true (no new sale)
    else new
        DB-->>L: saved
        L->>B: instant Khmer confirmation
    end
```

Screenshot check:

```mermaid
flowchart LR
    P["Photo from cashier"] --> Q{"Caption starts<br/>with /receipt?"}
    Q -->|no| V["verify.py"]
    Q -->|yes| R["receipts.py"]
    V --> V1["OCR + pHash"] --> V2{"Rules"}
    V2 -->|"matching unused event"| OK["Verified"]
    V2 -->|"no event yet"| RV["Needs review"]
    V2 -->|"image reused, event used, amount differs"| SU["Could not verify"]
    R --> R1["OCR + parse<br/>total, date, supplier"] --> C["Confirmation card"]
    C -->|Confirm| E["Expense saved"]
    C -->|"Edit / Cancel"| C
```

**Key decisions**

| Topic | Decision | Why |
|---|---|---|
| Deduplication | Unique constraint on `(shop_id, source, external_ref)` | Correct under retries and concurrency, no Redis needed at MVP |
| Money | Integer minor units (amount x 100) for both KHR and USD | No floating-point drift |
| Time | Stored in UTC, displayed in UTC+7 (Cambodia has no DST) | Simple and unambiguous |
| Auth | One random API key per shop (`/key` in the bot) used as a Bearer token | Low friction; Telegram login + JWT is a later step |
| Messaging | Telegram webhook verified by a secret header | Reject forged updates |
| Scheduling | An asyncio loop inside the app | One fewer moving part; use a real scheduler when you run several instances |
| ML | No heavy models. Rules, regex, perceptual hash, weekday-average baseline | Baselines often win for tiny shops; add models only when a backtest beats them |

**What is deliberately not built from the original stack plan:** Redis (cache, streams), Kafka, JWT login, staff roles, MLflow, Prometheus/Grafana, object storage.

## 3. Repository layout

```
app/
  main.py        FastAPI app, bot command handling, Telegram webhook, REST endpoints, daily loop
  db.py          SQLAlchemy models and engine (DATABASE_URL), UTC+7 helper
  invoice.py     Invoice numbering and Khmer PDF rendering (fpdf2 + uharfbuzz text shaping)
  verify.py      Screenshot fraud check: OCR fields, pHash reuse, event matching, Khmer verdicts
  insights.py    Forecast, stock-out warnings, slow movers, top sellers, anomaly line, weekly digest
  receipts.py    Receipt parsing, confirmation card, duplicate check, expenses, profit view
static/
  index.html     Dashboard: 7-day sales chart and stock list (paste the key from /key)
tests/           pytest suites per module (test_ledger, test_verify, test_insights, test_receipts)
Dockerfile, docker-compose.yml, .env.example, requirements.txt
```

## 4. Data model

| Table | Purpose |
|---|---|
| `shops` | Shop profile, owner Telegram ID, API key, plan |
| `consents` | One row per consent scope: `read_payments`, `screenshots`, `receipts`, `insights`; revocable |
| `payment_events` | Normalized incoming payments; unique `(shop_id, source, external_ref)` |
| `sales` | Every sale (`khqr` or `cash`), amount, currency, time |
| `products`, `sale_items` | Stock, price, low-stock threshold; items sold per sale |
| `invoices` | Per-shop numbering (INV-00001), one per sale |
| `verification_requests` | Screenshot checks: pHash, extracted fields, verdict, reason codes, merchant label |
| `expenses` | Receipt to pending card to confirmed expense, with OCR proposal and edit trail |
| `audit_logs` | Actions with shop ID; deletion keeps only a non-personal record |

`/delete` (confirmed twice) hard-deletes a shop and all its rows.

## 5. Run it

Requirements: Python 3.12. OCR needs the Tesseract binary with Khmer data (the Dockerfile installs it). PDFs need a Khmer font (Windows `KhmerUI.ttf`, any `Khmer*.ttf` under `/usr/share/fonts`, or set `FONT_PATH`).

```
pip install -r requirements.txt
uvicorn app.main:app --reload          # SQLite file khmerbooks.db, dashboard at http://127.0.0.1:8000/
python -m pytest                       # all tests
docker compose up                      # app + PostgreSQL (copy .env.example to .env first)
```

**Environment variables**

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | Default `sqlite:///khmerbooks.db`; Docker uses PostgreSQL |
| `TELEGRAM_BOT_TOKEN` | Bot token. Without it the bot logic runs but nothing is sent |
| `TELEGRAM_WEBHOOK_SECRET` | Required; requests to `/telegram` without it are rejected |
| `SUMMARY_HOUR` | Hour (Phnom Penh time) for the daily summary, default 20 |
| `FONT_PATH` | Khmer-capable `.ttf` for invoices |

**Connect Telegram** (needs a public HTTPS URL):

```
https://api.telegram.org/bot<TOKEN>/setWebhook?url=<HTTPS_URL>/telegram&secret_token=<WEBHOOK_SECRET>
```

## 6. Bot commands

| Command | What it does |
|---|---|
| `/start NAME` | Create the shop |
| `/agree` | Consent to record payment data (required first) |
| `/cash 5000 [USD]` | Record a cash sale |
| `/today` | Today's totals, low-stock warnings, anomaly line |
| `/product NAME PRICE QTY [LOW]` | Create or update a product |
| `/sell NAME QTY`, `/restock NAME QTY`, `/stock` | Sell from stock, add stock, list stock |
| `/link NAME QTY` | Attach the latest KHQR payment to a product and subtract stock |
| `/invoice` | PDF invoice for the latest sale (also `GET /invoice/{sale_id}.pdf`) |
| `/agreeshots` then send a photo | Payment screenshot check: verified, review or could not verify, with reasons and Genuine/Fake buttons |
| `/agreereceipts` then photo with caption `/receipt` | Receipt scan: confirmation card, Confirm or Cancel |
| `/edit total\|date\|supplier\|category VALUE` | Correct the pending receipt card |
| `/profit` | Sales minus confirmed expenses, today and this month |
| `/insights`, `/insights on\|off` | Forecast and stock digest now; weekly Sunday digest on or off |
| `/key` | Your dashboard and API key (keep it secret) |
| `/delete` (twice) | Delete all shop data |

## 7. REST API

All calls except the webhook need `Authorization: Bearer <key>`.

| Endpoint | Purpose |
|---|---|
| `POST /ingest` | Record a payment: `{external_ref, amount, currency, source}`. Replays return `{"duplicate": true}`. Needs `/agree` |
| `GET /summary?day=YYYY-MM-DD` | Daily totals per currency |
| `GET /stock` | Products with a low-stock flag |
| `GET /forecast` | 7-day forecast with ranges, confidence, and model-vs-naive error |
| `GET /invoice/{sale_id}.pdf` | Invoice PDF |
| `GET /export.csv` | All sales |
| `POST /telegram` | Telegram webhook (secret header, no Bearer) |

## 8. How the upgrades decide things

- **Fraud check (Upgrade 1).** Verdict is Verified only when a matching payment event exists for the shop (same reference, or same amount within 30 minutes) and it has not already been used. It is Suspicious if the image was seen before at any shop (perceptual hash), the event was already claimed, or amounts differ. Otherwise Needs Review. Wording is neutral and advisory; a screenshot alone never proves payment.
- **Forecast (Upgrade 2).** Prediction is the mean of the same weekday over the previous 4 weeks, with an 80% range from backtest residuals and a low-confidence label under 28 days of history. Stock-out day uses the last 14 days of unit sales and needs at least 3 sale days. Anomaly line needs 28+ days of history.
- **Receipts (Upgrade 3).** Total comes from a "total/សរុប" line, else the largest number (flagged low confidence). Khmer numerals and dd/mm/yyyy dates are parsed; future dates are dropped. Nothing becomes an expense until the owner confirms; duplicates are refused.

## 9. Status and honest limits

Built and tested (synthetic data and fake OCR text): ledger, dedupe, consent, stock, invoices, fraud check rules, forecast baseline, receipt parsing and expenses.

Not verified yet:

- Real Khmer OCR accuracy on bank-app screenshots and receipts (Tesseract not benchmarked; a PaddleOCR comparison is planned).
- The Telegram webhook against real Telegram, the Docker build, and the PostgreSQL path.
- Blur and darkness thresholds for receipt photos are guesses.
- Forecast accuracy on real shops. Synthetic results prove the pipeline only.

Not built:

- **Core:** the payment data source is still an open question (`/ingest` is a generic adapter), staff roles, Telegram-login JWT, a soft-delete window, tax-ready reports, CamInvoice.
- **Fraud:** image forensics, anomaly model, recipient check, fraud dashboard, retraining, an index for hash lookup (it scans linearly).
- **Forecasting:** Prophet or LightGBM, reorder suggestions, holiday calendar, USD forecasts, insight feedback, forecast logging table, dashboard charts.
- **Receipts:** line items and stock matching, supplier learning, PDF input, handwriting, deskew, expense export, encrypted image storage.

## 10. Legal notes

- Payment services in Cambodia need an NBC licence; this product avoids it by never handling funds.
- No comprehensive personal data law is in force. The E-Commerce Law (2019) and the draft Personal Data Protection law guide the design: consent log, minimum data, deletion on request.
- Outputs are not tax advice, not official accounting documents and not payment services; invoices and receipt cards say so.
- Confirm all legal points, including image and record retention periods, with a Cambodian lawyer or accountant.
