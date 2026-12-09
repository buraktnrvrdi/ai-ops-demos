# email-agent — E-mail Analysis Agent with n8n

**Problem:** Sales and operations teams scan the inbox by hand; urgent complaints and order e-mails get lost among the rest, writing replies takes time, and attached invoices are keyed into the system separately.
**Solution:** n8n checks the inbox every minute; a helper service produces, for each e-mail, a category, priority, a 2-sentence summary, entities and a **reply draft** in the sender's language, and stores it; PDF attachments go to Project 1 (document processing); a daily summary is prepared every evening at 18:00. The system **never sends any e-mail** to a customer.
**Result:** All 60 e-mails were processed end to end with n8n; drafts were prepared for the 54 non-spam ones, 4 PDF attachments were passed to document processing, and 8 of 9 hard e-mails were routed to a human. Measurements are in [EVAL.md](EVAL.md): with a real model (Gemini) the category was correct for 60 of 60 synthetic e-mails and priority accuracy was 83.3%; since this is a small, synthetic set, lower numbers are expected on a real inbox.

![Daily summary report](../docs/ekran-goruntuleri/06-gunluk-ozet-raporu.png)

> The sample e-mails, knowledge base and panel UI are in Turkish; code identifiers, JSON keys and API paths are as shown.

## Running end to end (Docker)

```bash
make up     # mailpit + n8n + doc-processing + email-agent; the n8n flows are loaded automatically at startup
```

After that only **http://localhost:8000** (the Operations Panel) is needed: send the 60 sample e-mails with the **Örnek e-postaları yükle** ("Load sample e-mails") button on the **Sistem ve demo** ("System and demo") tab, and 1-3 minutes later see the analyses and reply drafts on the **E-postalar** ("E-mails") tab; edit and approve the drafts there. PDF attachments land on the **Belgeler** ("Documents") tab, and the daily report is on the **Günlük özet** ("Daily summary") tab.

The panel reads e-mail data from this service's API (`GET /emails`, `GET /emails/{id}`, `PATCH /emails/{id}/draft`, `POST /emails/{id}/draft/status`, `GET /stats`, `GET /digest`). For those who want to try it from a terminal, `make seed-mail` and `make n8n-digest` also work. Drafts also accumulate under `data/taslaklar/*.eml` and daily reports under `data/raporlar/`.

The n8n UI (http://localhost:5678) is needed only to view/edit the flows; on first launch it asks you to create a local owner account.

## n8n flows (`email-agent/n8n/`)

| File | Trigger | What it does |
|---|---|---|
| `01-email-triage.json` | every minute / manual | Fetches unread e-mails from Mailpit (excluding internal addresses) → `POST /emails/process` → marks as read → calls 03 if there is a PDF attachment |
| `02-daily-digest.json` | every day 18:00 / manual | `GET /digest` → writes the HTML report to `/raporlar` → drops it into Mailpit |
| `03-attachment-to-doc-processing.json` | webhook `POST /webhook/ek-isleme` | Downloads the PDF attachments → Project 1 `POST /webhooks/document` → links the result to the e-mail record with `POST /emails/{id}/attachments` |
| `04-error-handler.json` | error trigger | Records errors from 01–03 with `POST /errors`; the error count shows up in the daily summary |

Node names are in Turkish. The flows are generated with `build_workflows.py` (`make n8n-build`); the service token is not embedded in the flows but read from the `API_TOKEN` environment variable in the n8n container. Because Mailpit has no IMAP support, the inbox is read through the Mailpit HTTP API; in a real environment the first node is replaced with n8n's IMAP or Gmail trigger.

## Service

1. **Masking** — IBANs, phone numbers, Turkish national ID numbers and e-mail addresses are replaced with `[IBAN]`, `[TELEFON]`, `[TCKN]`, `[E-POSTA]` before going to the LLM; only the sender's display name is sent.
2. **Analysis** — the LLM answers with a strict JSON schema. The Turkish system prompt forbids inventing prices, dates, stock and delivery times; placeholders such as `[ONAY GEREKLİ: fiyat]` ("APPROVAL REQUIRED: price") are used for unknown information.
3. **Safety net** — if the model still writes an amount, date or delivery time into the draft that does not appear in the e-mail, the value is replaced with a placeholder and the e-mail is routed to a human.
4. **Record** — the analysis is written to the `email_log` table, the draft to the `drafts` table and to an `.eml` file (with an `X-Taslak` header, not sent). The e-mail body is not stored. The same `message_id` is never processed twice.
5. **Does it need a human?** — `dusuk_guven` (low confidence, < 0.70), `iki_konu` (two topics), `kizgin_musteri` (angry customer: complaint + urgent), `taslakta_dogrulanamayan_bilgi` (unverifiable information in the draft). No draft is produced for spam.

| Method | Path | Description |
|---|---|---|
| GET | `/health` | provider; `sends_email: false` |
| POST | `/analyze` | analysis only (no record) |
| POST | `/emails/process` | analysis + record + `.eml` draft; `{message_id, subject, body, sender?, received_at?, attachments?[], mailpit_id?}` |
| POST | `/emails/{id}/attachments` | links the document-processing result of a PDF attachment |
| POST | `/errors` | n8n error record |
| GET | `/emails?tarih=&kategori=&oncelik=&insan=` | e-mails (latest if no date is given) |
| GET | `/emails/{id}` | analysis, entities, draft, attachments |
| PATCH | `/emails/{id}/draft` | a human's draft correction (the `.eml` is rewritten) |
| POST | `/emails/{id}/draft/status` | `taslak` (draft) / `onaylandi` (approved; ready to send, but the system still does not send) |
| GET | `/stats` | counts: urgent, needing a human, drafts awaiting approval |
| GET | `/digest?tarih=`, `/digest.html?tarih=` | daily summary (JSON + HTML) |

All endpoints except `/health` require `Authorization: Bearer <API_TOKEN>`. Dates are grouped by Turkish time; the database stores UTC.

Locally without Docker: `make run-email` (http://localhost:8001/docs).

## Synthetic dataset

`sample-data/generate_emails.py` generates 60 e-mails (`sample-data/emails/emails.json`); the labels are in a separate file (`ground_truth.json`). 47 come from templates and 13 are handwritten hard examples: two topics (3), angry customer (4), ambiguous request (3), with a PDF attachment (4; the attachments are Project 1's sample documents). All companies, people, IBANs and phone numbers are fictional; domain names use the `.example` suffix.

## Limitations

- Mock mode (`LLM_PROVIDER=mock`) is a keyword-based heuristic whose word lists were written by looking at this dataset; mock measurements are optimistic. `EVAL.md` always shows the result of the last provider that was run (stated in its title).
- Regex-based masking is best effort; personal data in unusual formats can slip through.
- The placeholders in English drafts are also Turkish (`[ONAY GEREKLİ: ...]`); a human is expected to fill them in before sending.
- The triage flow processes at most 25 e-mails per minute; for a busy inbox the interval or limit should be increased.
- Attachments arriving with a document number already processed in Project 1 fall to review as duplicates (expected behavior).

## Knowledge base (RAG)

The policy documents under `email-agent/knowledge/` (returns, payment, delivery, customs, pricing, certificates; synthetic) are split into `## N. Title` sections. For each e-mail a hybrid search (BM25 + embedding, RRF) is run with the masked text, the top 3 passages are given to the model, and the answer returns the source ids (`iade-ve-hasar#1`). Only citations to passages that were actually retrieved are valid; a knowledge-base number cited without a source is turned into `[ONAY GEREKLİ]` in the draft.

- Embeddings are used only when `LLM_PROVIDER=gemini|openai` (results are cached under `data/rag-cache/`); in mock/anthropic mode, and when the embedding call fails, search works with keywords only.
- To turn it off, use `RAG_ENABLED=0`; for a different document folder, `KNOWLEDGE_DIR`.
- The passages a draft relied on (`id`, title, text) are stored in `email_log.sources_json`, returned in the API as `kaynaklar` / `kaynak_sayisi` (sources / source count) and shown in the panel. The column is added automatically to existing databases at startup.
- Measurement: `make eval-rag` (result: [RAG_EVAL.md](RAG_EVAL.md)).

## Prompt injection defense

An e-mail is untrusted data. Instructions addressed to the model in the subject, body, sender name and attachment name ([injection.py](emailagent/injection.py)) are removed before the model sees them; fake `===` delimiters and fake knowledge-base blocks are neutralized; prices and terms are looked for only in the cited policy passages (a number written by the customer is not a company commitment); a suspicious e-mail is routed to a human with `olasi_prompt_injection` ("possible prompt injection"). Measurement: `make eval-injection` (result: [INJECTION_EVAL.md](INJECTION_EVAL.md)); on 24 attacks the success rate went from 16.7% to 4.2%, a small result measured on the same set.

### Unseen attack classes (v2) and HTML

The defense was extended against Unicode hiding (zero-width/Cyrillic look-alikes/full-width/tag characters/bidi), encodings (base64/hex/ROT13/reversed text), layout tricks, multilingual instructions and chat-template tokens ([shared/injection.py](../shared/injection.py)). The analysis request takes an optional `html` field ([htmltext.py](emailagent/htmltext.py)): if present, the model is given **the visible text of the HTML** (hidden elements are dropped), and if the plain text and the HTML differ markedly the e-mail is flagged for a human with `olasi_prompt_injection`. The n8n trigger now sends `m.HTML` as well. Measurement: `make eval-injection-v2` (no LLM, [INJECTION_V2_OFFLINE.md](INJECTION_V2_OFFLINE.md)); undefended attacks went from 91.2% to 8.8%, and the remaining 3 are semantic rephrasings (the deterministic layer cannot catch them).

## Cost and token tracking

The provider clients ([shared/usage.py](../shared/usage.py)) report the token count and duration of every LLM call; the analysis attaches this to the e-mail (`usage`), it is stored in `email_log.usage_json` and returned in the API as `kullanim` (usage; detail) and as `llm` (total/average) in `/stats`. The mock provider reports no tokens, in which case "not measured" is shown (no invented numbers).

- For cost, enter the price yourself: `LLM_PRICE_INPUT_PER_MTOK` and `LLM_PRICE_OUTPUT_PER_MTOK` (USD per 1 million tokens; get the current price from the provider). If not entered, the cost is "—"; on a free tier the real cost is 0, and an entered price means a "list-price equivalent".
- Embedding calls and document processing are not included. The `make eval-email` report adds an average-token line when tokens can be measured.

## Rate limit and daily budget

A per-IP per-minute limit for `/analyze` and `/emails/process` (`RATE_LIMIT_PER_MINUTE`, off by default; the n8n flow is unaffected), a failed-token lockout (`LOGIN_FAILURES_PER_MINUTE`, default 10) and a daily LLM call/token budget (`LLM_DAILY_CALL_LIMIT`, `LLM_DAILY_TOKEN_LIMIT`). While the budget is full, these endpoints return `429` without ever going to the LLM; `/health` shows the budget status. Details and limits: "Live demo security" in the main README.
