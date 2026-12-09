# doc-processing — Commercial Document Processing

**Problem:** Reading invoice, packing list and proforma PDFs by hand and keying them into a system is slow and error-prone.
**Solution:** PDF → text (for scans: image + a vision-capable LLM) → `value + confidence` per field → rule-based validation → low-confidence or faulty documents go to the **Review Queue** → human approval → SQL → Excel/CSV.
**Result:** With a real model (Gemini) on 30 synthetic documents: 99.9% field accuracy and 0 wrong auto-approvals; every document with wrong totals, missing fields, duplicates or scans fell to review. The 3 silent errors found in the first measurement were closed with source-verification checks (measured on the same dataset, see the main README). Details: [EVAL.md](EVAL.md).

![Review screen](../docs/ekran-goruntuleri/02-inceleme-ekrani.png)

> The panel UI is available in English and Turkish (`TR | EN` switch); the sample data is in Turkish. Code identifiers and JSON keys are in English.

## Running

```bash
make setup     # virtualenv + dependencies + .env
make demo      # generates 30 synthetic PDFs, processes them, fills the demo database
make run       # http://localhost:8000  (log in with API_TOKEN from .env)
make eval      # accuracy measurement against ground truth -> doc-processing/EVAL.md
make test
```

`LLM_PROVIDER=mock` (the default) needs no key. For a real model, set `LLM_PROVIDER=openai`, `anthropic`, `gemini` (free tier) or `ollama` (local) in `.env` together with the matching key. `make demo` resets the demo database.

## Processing pipeline

1. **Extraction** — the text layer is read with `pdfplumber`; if there is none (a scan), the pages are rendered to images and sent to a vision-capable model. The LLM must return `value` + `confidence` for every field (strict JSON schema).
2. **Validation** (`validation.py`) — line totals, subtotal, subtotal + VAT = grand total, plausibility of the VAT rate, ISO date / currency, Incoterms, HS code format, required fields by document type, duplicates (document number + seller). A failed rule caps the field's confidence at 0.4, so even a confidently wrong model falls to review.
3. **Decision** — if there is any issue or a field with confidence below 0.80, the status is `pending_review`; otherwise `auto_approved`.
4. **Review** — a human corrects the fields, approves or rejects. Every change is written to the `audit_log` table (who, when, which field, old → new).
5. **Export** — approved and auto-approved documents are exported to SQL tables (`documents`, `line_items`), to Excel (`Belgeler` = documents, `Kalemler` = line items, `İnceleme Gerekenler` = needing review) and to CSV.

## API

All endpoints except `/health` require `Authorization: Bearer <API_TOKEN>` (the review screen uses the same token via an HttpOnly, SameSite=Strict cookie). An optional `X-Actor` header sets the name written to the audit log.

| Method | Path | Purpose |
|---|---|---|
| POST | `/documents` | upload a PDF (max 10 MB) and process it |
| GET | `/documents?status=` | list (pending first, lowest confidence first) |
| GET | `/documents/{id}` | details: values, confidences, issues |
| GET | `/documents/{id}/pdf`, `/documents/{id}/preview.png`, `/documents/{id}/audit` | original file, first-page preview, audit log |
| PATCH | `/documents/{id}/fields` | `{"changes": {"subtotal": "1234.50", "items[0].unit": "kg"}}`, re-validates |
| POST | `/documents/{id}/approve`, `/reject` | human decision (only from the `pending_review` state) |
| GET | `/stats` | documents processed, auto-approval rate, average duration, queue size |
| GET | `/export.xlsx`, `/export.csv` | export |
| POST | `/webhooks/document` | multipart `file` + optional `source_ref` (e-mail id); for n8n |

## Prompt injection defense

A PDF is untrusted data. The model is given **the text visible on the page**, not the PDF's text layer ([visible.py](docproc/visible.py)): characters that are white, smaller than `3` points or off the page are dropped, and a document with hidden text falls to human review with the reason `hidden_text`. Instructions addressed to the model ([shared/injection.py](../shared/injection.py)) are stripped and the document is flagged `possible_injection`; if the extracted amounts do not appear in the document's text, it goes to a human with `not_in_source`. Measurement: `make eval-doc-injection` (result: [INJECTION_EVAL.md](INJECTION_EVAL.md)); silent corruption went from 30.8% to 0% with the mock, but since the mock does not follow instructions, the behavior of a real, instruction-following model has not been measured yet.

## Notes and limitations

- In spreadsheet output, cells starting with `= + - @` are prefixed with `'` (formula injection protection).
- Uploaded files are stored under random names; the original file name is sanitized and kept only as a label.
- Logs pass through a personal-data masking filter; document text is never written to logs or error messages.
- Authorization is a single shared token: enough for a demo, not a multi-user system.
- The mock "LLM" is a regex heuristic: it cannot read scans and is not a measure of model quality.
