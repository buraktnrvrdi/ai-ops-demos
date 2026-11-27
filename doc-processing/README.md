# doc-processing — Ticari Evrak İşleme

**Problem:** Fatura, packing list ve proforma PDF'lerini elle okuyup sisteme girmek yavaş ve hataya açık.
**Çözüm:** PDF → metin (taramaysa görüntü + vision LLM) → alan bazında `value + confidence` → kural tabanlı doğrulama → düşük güvenli/hatalı belgeler **İnceleme Kuyruğu**'na → insan onayı → SQL → Excel/CSV.
**Sonuç:** Ölçülen sayılar için bkz. [EVAL.md](EVAL.md) (sağlayıcı etiketli; mock modu gerçek model doğruluğu iddia etmez).

## Run

```bash
make setup     # venv + dependencies + .env
make demo      # generates 30 synthetic PDFs, processes them, fills the demo database
make run       # http://localhost:8000  (log in with API_TOKEN from .env)
make eval      # accuracy vs. ground truth -> doc-processing/EVAL.md
make test
```

`LLM_PROVIDER=mock` (default) needs no key. For a real model set `LLM_PROVIDER=openai` (or `anthropic`) and the key in `.env`. `make demo` resets the demo database.

## Pipeline

1. **Extract** — `pdfplumber` text layer; if there is none (scan) pages are rendered and sent as images to a vision-capable model. The LLM must return `value` + `confidence` for every field (strict JSON schema).
2. **Validate** (`validation.py`) — line totals, subtotal, subtotal + VAT = total, VAT-rate plausibility, ISO dates / currency, Incoterms, HS-code format, required fields per document type, duplicate (number + seller). A failed rule caps the field's confidence at 0.4, so a confidently wrong model still ends up in review.
3. **Decide** — any issue or field below 0.80 confidence → `pending_review`; otherwise `auto_approved`.
4. **Review** — a human corrects fields and approves/rejects. Every change is written to `audit_log` (actor, time, field, old → new).
5. **Export** — approved and auto-approved documents → SQL tables (`documents`, `line_items`), Excel (`Belgeler`, `Kalemler`, `İnceleme Gerekenler`) and CSV.

## API

All endpoints except `/health` need `Authorization: Bearer <API_TOKEN>` (the review UI uses an HttpOnly, SameSite=Strict cookie with the same token). Optional `X-Actor` header sets the name recorded in the audit log.

| Method | Path | Purpose |
|---|---|---|
| POST | `/documents` | upload a PDF (≤ 10 MB), process it |
| GET | `/documents?status=` | list (pending first, least confident first) |
| GET | `/documents/{id}` | detail: values, confidences, issues |
| GET | `/documents/{id}/pdf`, `/documents/{id}/audit` | original file, audit trail |
| PATCH | `/documents/{id}/fields` | `{"changes": {"subtotal": "1234.50", "items[0].unit": "kg"}}`, re-validates |
| POST | `/documents/{id}/approve`, `/reject` | human decision (only from `pending_review`) |
| GET | `/stats` | processed, auto-approval rate, avg. time, queue size |
| GET | `/export.xlsx`, `/export.csv` | exports |
| POST | `/webhooks/document` | multipart `file` + optional `source_ref` (e-mail id), for n8n |

## Notes and limits

- Spreadsheet exports prefix cells that start with `= + - @` with `'` (formula injection).
- Uploads are stored under random names; the original filename is sanitised and only kept as a label.
- Logs pass through the PII masking filter; document text is never written to logs or error messages.
- Auth is a single shared token — fine for a demo, not a multi-user system.
- The mock "LLM" is a regex heuristic: it cannot read scans and is not a model-quality benchmark.
