# Production features

Everything here is **off by default**; the demo behaves exactly as before until you configure it. Settings are
environment variables (see `.env.example`); the **Integrations**, **Companies** and **Learned rules** pages in the panel
show their state.

| Feature | Turn it on with | Where to see it |
|---|---|---|
| [Bulk and ZIP upload](#bulk-upload-and-zip) | nothing (always available) | Documents → upload |
| [Real inbox (IMAP)](#real-inbox-imap) | `IMAP_HOST`, `IMAP_USER`, `IMAP_PASSWORD` | Integrations, E-mails |
| [Folder watch](#folder-watch) | `WATCH_DIR` | Integrations |
| [Registered companies](#registered-companies-and-supplier-matching) | nothing; `REQUIRE_KNOWN_SUPPLIER=1` for strict mode | Companies |
| [Purchase orders](#purchase-orders-and-price-history) | import orders (Excel/CSV) on the page | Purchase orders |
| [Price history alert](#purchase-orders-and-price-history) | on by default (`PRICE_ALERT_PCT=10`; `0` turns it off) | Document review |
| [Accounting / ERP export](#accounting--erp-export) | `EXPORT_WEBHOOK_URL` | Integrations, `GET /export.json` |
| [Notifications](#notifications) | `TELEGRAM_*`, `SLACK_WEBHOOK_URL` or `NOTIFY_WEBHOOK_URL` | Integrations |
| [Learned corrections](#learned-corrections) | on by default (`LEARNING_ENABLED=0` to stop applying) | Learned rules |
| [New document types](#new-document-types-without-code) | `DOC_TYPES_FILE` | Integrations |

## Bulk upload and ZIP

The upload box on **Documents** accepts several PDFs and `.zip` files at once (up to 100 PDFs per upload, 20 on the public
demo). The same is available as an API: `POST /documents/batch` with one or more `file` parts. Inside a ZIP only real PDFs
(`%PDF-` header, up to 10 MB each) are read; other entries are skipped and reported. Entry count, per-file and total size
are capped, and only the file name (never a path) is kept, so a hostile archive cannot escape or exhaust the server.

**E-mail attachments** already flow in through the n8n triage flow (`POST /webhooks/document`); see the e-mail agent README.

## Real inbox (IMAP)

```bash
IMAP_HOST=imap.gmail.com           # outlook.office365.com, or your company's IMAP server
IMAP_USER=sales@yourcompany.com
IMAP_PASSWORD=app-password         # Gmail/Outlook need an *app password*, not the normal one
IMAP_IGNORE_SENDERS=@yourcompany.com   # optional: skip internal mail
```

New e-mails are analyzed automatically (category, priority, summary, reply draft), and PDF attachments become documents,
exactly like the manual **Import e-mail** page. **The connection is read-only**: the folder is opened read-only and mail is
fetched with `BODY.PEEK`, so nothing is marked as read, moved or deleted, and the system never sends an e-mail (there is no
SMTP code at all). The panel remembers the last UID per mailbox in its database, so a restart never reprocesses mail; the
e-mail agent additionally skips a repeated `Message-ID`. On the first connection only the last `IMAP_SINCE_DAYS` (default 7)
days are fetched, so an old inbox cannot burn your LLM budget; `IMAP_MAX_PER_POLL` (default 25) bounds each round. If the
e-mail service is down or the daily budget is full, the round stops and continues from the same e-mail later. After three
failed rounds in a row a `hata` notification is sent (once a day). Press **Test connection** on the Integrations page after
configuring; it only counts messages. This replaces the Mailpit + n8n path for real use (Mailpit/n8n stay for the demo).

**Getting an app password:** Gmail: Google Account → Security → 2-Step Verification → App passwords (IMAP must be enabled).
Outlook/Microsoft 365: the admin must allow IMAP and app passwords (or basic auth) for the mailbox; OAuth is not supported.

## Learning each user's writing style

Reply drafts normally use one generic corporate style. With `IMAP_SENT_FOLDER=auto` (or the folder's name) the system also
reads the mailbox's **Sent** folder, read-only like the inbox, and learns *how this person writes*: how they greet
("Sayın Ahmet Bey," vs "Merhaba Ayşe,"), how formal they are, how long their replies are, how they sign off and sign.
Later drafts for that user follow the same form: a recipient they have written to before gets the greeting used last
time; for a new recipient the user's usual greeting pattern is used with the recipient's name filled in.

* **Only form is stored, never content.** For every sent e-mail the system keeps the greeting line, closing phrase, signature
  (lines with phone numbers, e-mail addresses or links are dropped), word count, language and formality. The body is read once
  in memory and discarded; the table has no column for it. Quoted old threads and forwards/auto-replies are ignored.
* **No model call, no cost.** Extraction is rule-based, so nothing about past mail is sent to an LLM provider. The profile
  reaches the model only as a short note ("greeting: …, closing: …, about 45 words") when a draft is written.
* **Facts still come from the knowledge base.** Prices, dates and promises are never learned from old mail; the
  `[ONAY GEREKLİ: …]` guard and the 120-word limit apply as before. The style note is marked as form-only data.
* **It needs enough evidence.** A recipient-specific greeting is used after one sent mail; the general profile needs at least
  3 samples. Up to 300 samples per user are kept; older ones are dropped. The first run reads the last
  `IMAP_SENT_SINCE_DAYS` (default 90) days, 50 mails per round.
* **Several users:** each mailbox account has its own profile. A draft for an e-mail that arrived in a connected mailbox uses
  that mailbox owner's style. For e-mails without a known account (manual import, n8n) the style is applied only if exactly one
  account has been learned.
* **Delete:** `DELETE /style/samples?owner=address` on the e-mail service removes everything learned about one user.
  Only learn from mailboxes whose owner knows and agrees (data protection rules apply to staff mail too).
* **The Writing style page** (admin menu → *Yazım üslubu* / *Writing style*) shows, per mailbox account, what was learned
  (greeting pattern, tone, typical length, closing, signature), how many examples came from sent mail and from edited drafts,
  and the people written to most often with the greeting used last time. No e-mail text is shown or kept.
* **Set it by hand.** Greeting, closing and signature can be typed in; a filled field **always wins** over what was learned,
  even for recipients written to before (`{ad}` / `{soyad}` become the recipient's first/last name). An empty field falls back
  to the learned value. A manual setting alone is enough, no sent mail is needed.
* **Learn from your edits.** When you rewrite a draft and press *Approve*, the approved text counts as an example, the most
  reliable one because it is exactly what you wanted to send. A draft approved **without** changes teaches nothing (approving the
  default text is not your style). This needs to know whose draft it is: it works for e-mail that arrived in a connected mailbox,
  and for manual imports only if exactly one account has been learned.
* **Turn it off.** The per-user switch stops both learning and applying; what was already learned is kept until you press
  *Delete what was learned* (also `DELETE /style/samples?owner=address` on the e-mail service).
* Check what was learned from the API: `GET /style/overview` (all accounts) or `GET /style/profile?owner=address&to=recipient`.

## Folder watch

```bash
WATCH_DIR=/app/data/inbox          # a folder the panel can read and write
WATCH_INTERVAL_SECONDS=30
```

Drop PDFs or ZIPs into the folder (a scanner's "scan to folder" works). Files are processed once they stop changing, with
the actor name `klasor-izleme` in the audit log, then moved to `islendi/` (processed) or `hata/` (not a PDF, too large, or
processing failed). Nothing is ever deleted. If the daily LLM budget is full the files simply wait. A background worker
inside the panel process does this; `WORKER_ENABLED=0` turns all background work off.

## Registered companies and supplier matching

When you approve a document its seller is registered automatically. You can also add companies by hand or import a CSV
(`name;tax_no`). A seller on a new document is matched in this order: **tax number**, then **core name** (legal suffixes
such as Ltd., Şti., GmbH, S.r.l., A.Ş. and generic words such as "Ürünleri" or "Foods" are ignored, accents and case too),
then a very similar name. So `Ege Zeytin Ürünleri San. Ltd. Şti.` and `EGE ZEYTİN` are the same company.

Two checks feed the review queue:

- the name matches but the **tax number differs** from the registered one (`tax_id_mismatch`): either a different company
  with a similar name or a misread number;
- with `REQUIRE_KNOWN_SUPPLIER=1`, a seller who is **not registered** goes to review (`unknown_supplier`), useful for a closed
  supplier list.

Duplicates can be merged on the page; the other spelling is kept as an alias.

## Purchase orders and price history

**Purchase orders.** Import orders on the **Purchase orders** page from Excel or CSV, one row per order line (a sample file
is linked there). Required columns: order no, product, quantity; optional: order date, supplier, tax ID, product code, unit,
unit price, currency. Common ERP column names (Stok Adı, Cari Unvan, Döviz, PO No …) are recognised; existing order numbers
are skipped. When an invoice arrives it is matched to an order: the e-Fatura `OrderReference` if present, otherwise the
supplier's order whose lines match the invoice items best (spelling differences are tolerated). Then:

- unit price differs from the order by more than 0.5% → `order_price_mismatch`;
- invoiced quantity (this and earlier invoices together) exceeds the ordered quantity → `order_qty_exceeded`;
- an invoice item that is not on the order → `order_item_missing`;
- an order number on the e-Fatura that is not registered → `order_not_found`; a supplier that has orders but none matches
  the items → `order_unmatched`.

Suppliers without any imported orders are not checked. The page shows each order's status (open, partly invoiced,
completed) and the invoices linked to it.

**Price history.** For invoices, every item is compared with the same product from the same supplier on the most recent
earlier approved invoice in the same currency. An increase above `PRICE_ALERT_PCT` (default 10%) sends the invoice to
review (`price_increase`) with the previous invoice, date and price in the message. Decreases are not flagged; pro formas
are not part of the history.

## Accounting / ERP export

```bash
EXPORT_WEBHOOK_URL=https://automation.example.com/hooks/invoices
EXPORT_WEBHOOK_SECRET=change-me      # optional, enables the signature
PUBLIC_BASE_URL=https://panel.example.com
```

Every document that is **approved by a human or auto-approved** is queued and POSTed as JSON, once. There is no built-in
connector for Logo, Mikro or Paraşüt, because each has its own API and licensing; the webhook is meant for n8n, Make,
Zapier or a small script of yours that maps these fields to your accounting software. Body:

```json
{
  "event": "document.approved",
  "document": {"id": 12, "filename": "inv.pdf", "type": "commercial_invoice", "status": "approved",
               "approved_by": "human", "confidence": 0.93, "company_id": 3,
               "url": "https://panel.example.com/ui/documents/12"},
  "fields": {"document_number": "INV-EZ-2026-0643", "issue_date": "2026-10-06", "seller_name": "...",
             "currency": "TRY", "subtotal": 1506661.93, "vat_amount": 150666.2, "total_amount": 1657328.13},
  "items": [{"position": 1, "description": "...", "hs_code": "1902.19", "quantity": 6315, "unit": "adet",
             "unit_price": 34.85, "total": 220077.75}]
}
```

If `EXPORT_WEBHOOK_SECRET` is set, the request carries `X-Docproc-Signature: sha256=<HMAC-SHA256 of the raw body>`; verify it
before trusting the call. Delivery is retried with backoff (1, 5, 30, 120, 360 minutes, six attempts), failed jobs show on
the Integrations page with a **Retry** button, and **Also export past approved documents** queues the existing backlog the
first time. To pull instead of push: `GET /export.json?after_id=N` (Bearer token) returns the same bodies in pages.

## Notifications

```bash
TELEGRAM_BOT_TOKEN=123456:ABC...   TELEGRAM_CHAT_ID=-100123456789
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
NOTIFY_WEBHOOK_URL=https://automation.example.com/hooks/alerts     # {"event","text","document_id"}
NOTIFY_EVENTS=inceleme,hata,vade,acil
NOTIFY_DAILY_AT=08:30          # Turkey time
NOTIFY_DUE_DAYS=7
```

| Event | Sent when |
|---|---|
| `inceleme` | a document needs review |
| `hata` | a document could not be processed |
| `vade` | once a day after `NOTIFY_DAILY_AT`: invoices overdue or due within `NOTIFY_DUE_DAYS` days |
| `acil` | the e-mail agent marked an e-mail urgent (each e-mail once) |

The **Send a test notification** button on the Integrations page checks the channels. Message texts are Turkish.

## Learned corrections

If a human fixes the same thing on the same seller twice (`LEARN_MIN_COUNT`), the system remembers it and fixes it on the
next documents by itself:

- a **repeating field**: currency `TL` → `TRY`, Incoterms, ports, unit, HS code, party names and tax numbers;
- a **day/month swap** in dates (05/11 read as 11 May but meant 5 November), applied only when the date is ambiguous.

Amounts, document numbers and quantities are never learned (they differ on every document). An applied fix is written to
the document's audit log as `learned_correction`, gets a confidence of 0.85, and the document still passes every other check
(totals, source-text verification). If a human reverts a learned fix, that rule turns itself off; any rule can be turned
off or deleted on the **Learned rules** page. Rules are per seller and never leak to another one.

## New document types without code

```bash
DOC_TYPES_FILE=./doc-processing/belge_turleri.example.toml
```

Each `[[tur]]` in the TOML file adds a type: its code, its Turkish and English names, a short description for the model,
the required fields, whether line/subtotal/VAT checks apply, and whether its due date is tracked. The example file adds
purchase order, delivery note and customs declaration. A bad file stops the app at start with a message that names the
problem. Writing the code of a built-in type overrides its settings (for example to make Incoterms optional on commercial
invoices). The extraction schema is fixed, so a new type reuses the existing fields; a type that needs entirely new fields
still needs a code change.

## Limits worth knowing

- IMAP uses a user name and (app) password; OAuth-only mailboxes (some Microsoft 365 tenants) are not supported yet.
- The accounting export is generic JSON, not a certified e-invoice or an integration for a specific program.
- Learning is per seller and per field value; it is not a model retrain and cannot learn layout.
- Folder watch and the worker run inside the panel process; with several panel replicas each would scan the folder, so run
  one replica when `WATCH_DIR` is set.
- The outbox lives in the panel's database; back it up like the rest (`make backup`).
