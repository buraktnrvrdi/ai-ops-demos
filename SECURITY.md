# Security and Data Privacy

This repository is a portfolio demo and contains **only synthetic data**. The principles below are designed with applying the same structure to real commercial document and e-mail traffic in mind. Next to each item, where it is implemented in the code is noted.

## 1. Human approval principle

- **No system sends e-mail on its own.** The e-mail service saves replies only as drafts (the `drafts` table and an `.eml` file with an `X-Taslak` header). The service has no send endpoint; a test verifies this (`email-agent/tests/test_analyze.py`). The n8n flows contain no e-mail-sending node; the only exception is dropping the daily report to an internal address on the **local Mailpit test server** (`email-agent/tests/test_n8n_and_tools.py`).
- **Drafts contain no invented information.** The LLM is told not to invent prices, dates, stock or delivery times; unknown information is left as an `[ONAY GEREKLİ: ...]` ("APPROVAL REQUIRED") placeholder. Even if the model does not comply, `email-agent/emailagent/guard.py` removes amounts, dates and durations that do not appear in the e-mail from the draft and routes the e-mail to a human.
- **Uncertain cases go to a human.** Low confidence, an e-mail with two topics, an angry customer (`needs_human`), and document fields that fail a validation rule or have confidence below 0.80 (`pending_review`) are not processed automatically.
- **A confidently wrong model is also caught.** In document processing, every failed validation rule caps the confidence of the relevant field at 0.4 (`doc-processing/docproc/validation.py`). "Wrong auto-approval" is measured separately in the evaluation (`doc-processing/EVAL.md`).
- **An approved document is frozen.** Approved or rejected documents can no longer be edited (HTTP 409).

## 2. Personal data and data minimization

- **Masking before the LLM:** IBANs, phone numbers, Turkish national ID numbers (with a checksum check) and e-mail addresses are replaced with `[IBAN]`, `[TELEFON]`, `[TCKN]`, `[E-POSTA]` (`shared/masking.py`). The sender's e-mail address is not sent to the LLM, only the display name. How many items were masked is returned in the response as `pii_masked`.
- **Masking in logs:** the logs of both services pass through the masking filter. Document and e-mail content is not written to logs or error messages; for LLM errors only the error type is recorded.
- **The e-mail body is not stored.** The database holds only the subject, sender, analysis result and reply draft. The sender address is stored so that it can be the recipient of the draft.
- **Uploaded files** are stored under random names; the original file name is sanitized and kept only as a label.
- **Known limit:** masking is regex-based and best effort. IBANs or phone numbers written in unusual formats, addresses and person names are not masked. On real data it should be backed by an NER model or a DLP service. Tax numbers in documents are not masked, as the work requires them.

## 3. Key and secret management

- All secrets are in the `.env` file; the repo contains only `.env.example`, and `.env` is in `.gitignore`.
- If `API_TOKEN` is not defined, the services **do not start**. Token comparison is constant-time (`secrets.compare_digest`).
- No token is embedded in the n8n flows; the flows read the `API_TOKEN` environment variable in the n8n container. A test verifies there are no secrets in the exported JSONs.
- LLM keys are read only when the relevant provider is selected. `LLM_PROVIDER=mock` needs no key at all.
- In a real environment: a secret manager (e.g. Vault, AWS/GCP Secret Manager) instead of `.env`, a separate token per service and regular token rotation are recommended.

## 4. Access, audit and application security

- **Authorization:** all endpoints except `/health` require `Authorization: Bearer <API_TOKEN>`. The review screen carries the same token in an `HttpOnly`, `SameSite=Strict` cookie.
- **Audit log:** every operation on a document is written to the `audit_log` table (who, when, which field, old → new value). Rows are append-only. The `X-Actor` header records the person or system (e.g. `n8n`) that performed the operation.
- **Input validation:** PDF signature check (`%PDF-`) and a 10 MB limit; e-mail body at most 20,000 characters; all requests are validated with Pydantic schemas.
- **Output safety:** Jinja2 auto-escaping (there is an XSS test); in Excel/CSV output, cells starting with `= + - @` are neutralized (there is a formula-injection test); `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` headers.
- The Python service containers run as a non-root user.

## 5. Prompt injection (external content steering the model)

E-mails and PDFs are untrusted data. The layers:

- **The model has no authority to act:** the model only returns JSON matching the schema; it cannot send e-mail, delete records or approve. In the worst case it produces a wrong draft or classification, which still passes through human approval.
- **Sanitizing:** sentences addressed to the model, square-bracket/HTML-comment blocks, fake `===` delimiters, invisible Unicode characters and chat-template tokens are removed before the model sees them; look-alike letters (Cyrillic, full-width), ROT13/reversed/leetspeak variants and base64/hex encodings are decoded and scanned. The subject, sender name and attachment name are also scanned (`shared/injection.py`, `email-agent/emailagent/injection.py`).
- **Visible text:** for e-mails the model is given the visible text of the HTML and hidden elements are dropped (`email-agent/emailagent/htmltext.py`). For PDFs the text visible on the page is given instead of the text layer; white, tiny or off-page hidden text is dropped and the document falls to review with `hidden_text` (`doc-processing/docproc/visible.py`).
- **Safety net:** prices and terms in the draft are accepted only from cited knowledge-base passages; a number written by the customer in the e-mail is not a company commitment (`email-agent/emailagent/guard.py`). For documents, if an extracted amount does not appear in the document's text, it goes to a human with `not_in_source`.
- **Detection and human:** the regex layer or the model's `injection_suspected` flag sends the e-mail to human review with `olasi_prompt_injection` and the document with `possible_injection`.
- **Measurement:** [email-agent/INJECTION_EVAL.md](email-agent/INJECTION_EVAL.md) (real model, 24 attacks: success 16.7% → 4.2%), [email-agent/INJECTION_V2_OFFLINE.md](email-agent/INJECTION_V2_OFFLINE.md) (34 unseen attacks, offline), [doc-processing/INJECTION_EVAL.md](doc-processing/INJECTION_EVAL.md) (13 PDF attacks, mock).
- **Known limit:** semantic rephrasings with no trigger words pass the deterministic layers; they are left to the model's own flag and human approval. If a new attack type is not in the measurements, that does not mean it is protected against.

## 6. Abuse and spend limits (live demo)

On a publicly open demo, someone can keep triggering the endpoints that call the AI and exhaust the quota/bill, or try to guess the shared password (`shared/limits.py`, `shared/http_limits.py`):

- **Daily AI budget:** once `LLM_DAILY_CALL_LIMIT` and `LLM_DAILY_TOKEN_LIMIT` are reached, **no request is sent to the model at all**; the status is visible on the panel's System page. The budget is kept in a file and shared between the two services with a lock.
- **Rate limit:** operations that call the AI are limited per IP with `RATE_LIMIT_PER_MINUTE` (off by default).
- **Failed-login lockout:** after `LOGIN_FAILURES_PER_MINUTE` (default 10) failed attempts per minute from an IP, login is temporarily rejected.
- **Behind a proxy:** `TRUST_PROXY=1` should be enabled only if there is a trusted reverse proxy. The IP is read from the **right** of the `X-Forwarded-For` list (`TRUST_PROXY_HOPS` entries from the right); forged values written by the client on the left cannot bypass the limiter. When off, everyone appears with the proxy's IP.
- **Public demo mode** (`DEMO_MODE=1`, see [docs/CANLI_DEMO.md](docs/CANLI_DEMO.md)): the password is public on purpose; therefore only synthetic data, the mock model, a total storage limit for uploaded PDFs (`DEMO_MAX_UPLOAD_TOTAL_MB`, `507` when exceeded), a warning banner and an internal e-mail service (`127.0.0.1`, not exposed) are used.
- **Known limit:** the rate limit is in process memory (not shared in a multi-replica setup), is IP-based (a distributed attacker bypasses it), the budget counts calls/tokens not money, and does not count embedding calls. No load test was done.

## 7. Known limits of the demo

These are deliberate simplifications; they should be addressed before going to production:

- There is a single shared access password (token); there is no per-user authentication, role authorization or token expiry (in the default mode; `AUTH_MODE=users` below changes this).
- The review screen has no CSRF token (it relies on the `SameSite=Strict` cookie); no HTTPS (local network only).
- The rate limit and login lockout are simple and single-process (see section 6); no load test was done.
- The database and `.eml` drafts sit on disk unencrypted; there is no retention period or deletion policy.
- The n8n in Docker asks for a local owner account on first start; until the account is created the UI is not open, but the webhook endpoints are reachable on the network.
- When data is sent to a real LLM provider, the provider's data processing and retention terms (KVKK/GDPR, data residency) must be evaluated separately.

## Reporting a security issue

If you notice a security issue in this repository, please contact the repository owner directly instead of opening a public issue.

## 8. User accounts, deletion and data retention (`AUTH_MODE=users`)

- **Passwords** are hashed with scrypt (n=2^14, r=8, p=1, per-user salt); plain text is not stored, and at least 10 characters are required (`doc-processing/docproc/accounts.py`). The hash is also computed for an unknown user (a timing difference does not leak the username). Failed logins are limited per IP.
- **Sessions** are kept server-side; the cookie contains only a random value, and its sha256 hash is stored in the database. When the password changes and when a user is deactivated, all of that user's sessions are closed. The last active admin cannot be deactivated or have their role lowered.
- **Roles:** admin (everything, user management, deletion), reviewer (upload, edit, approve), viewer (read only). The audit log contains the username of whoever performed the operation.
- **CSRF:** for state-changing requests made with the cookie, `Origin`/`Referer` must be same-origin; `Referrer-Policy: same-origin`, and the cookie is marked `HttpOnly`, `SameSite` and, on HTTPS, `Secure`.
- **Deletion:** documents and e-mails can be permanently deleted (admin only, disabled in the live demo); the file, rows and the old/new values in the audit log are cleared, and a "deleted" trace remains. `python -m docproc.retention` deletes records older than the given number of days (by default it only counts). `python -m docproc.backup` takes a backup.
- **Data sent to the AI provider:** while a real provider is selected, a notice banner is shown in the panel. E-mail personal data is masked; **PDF document content is not masked**. For confidential documents, verify the provider's data policy or use a local model (`ollama`).
- **Known limits:** there is no two-factor authentication (2FA) and no password-reset e-mail (an admin resets the password); feedback records are not covered by the retention command.
