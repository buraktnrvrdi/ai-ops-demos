# Readiness for real use

This document honestly lists what is ready for opening the panel to a real team instead of the synthetic demo, how to set it up, and **what is still missing**.

## What is ready

| Topic | Status |
|---|---|
| User accounts and roles (admin / reviewer / viewer) | Ready, tested |
| Permanent deletion of documents and e-mails, retention period, backup | Ready, tested |
| Uploading several PDFs at once (up to 20) | Ready |
| E-mail import from an `.eml` file or pasted text (PDF attachments become documents) | Ready |
| Real inbox over IMAP (read-only, remembers its place, attachments become documents) | Ready, tested with a simulated server; try it on your own mailbox first: [docs/OZELLIKLER.md](OZELLIKLER.md#real-inbox-imap) |
| Document and e-mail search / filter | Ready |
| Accuracy report (from human corrections) and CSV | Ready; percentages are unreliable below 30 documents |
| In-panel feedback form, admin list | Ready |
| Warning that data goes to the AI provider | Ready |

## Setup (your own server)

1. In `.env`, set `AUTH_MODE=users`, a strong `API_TOKEN`, `LLM_PROVIDER` and its key. Leave `ADMIN_PASSWORD` and `COMPANY_NAME` empty: on the first visit the browser shows a **setup wizard** (`/kurulum`) that asks for the company (name, what it does, reply signature) and creates the first admin account. From another machine the wizard asks for a one-time **setup code** printed in the server log (`=== KURULUM KODU ===`); it is not the `API_TOKEN` and stops working after setup. The company details can be edited later under *Management → Company details*; the AI uses them to classify e-mails and to write drafts in the company's name. The built-in sample knowledge base (a fictional company's policies) is not used for a real company. Enter your own policies under *Management → Knowledge base* (title + free text, e.g. payment terms, return rules, delivery times): drafts take prices, terms and conditions only from these items and cite them; without items the drafts say `[ONAY GEREKLİ]`. (Advanced: `KNOWLEDGE_DIR` can still point to a folder of `.md` documents.)
2. Publish behind HTTPS (cookies automatically become `Secure`). If there is a reverse proxy, set `TRUST_PROXY=1` and the correct `TRUST_PROXY_HOPS`.
3. For a real server use the production stack (HTTPS, PostgreSQL, daily backup, healthchecks): **[docs/KURULUM.md](KURULUM.md)**. For a quick local try, `make up` (Docker) also works. Log in as the admin and add the team from the **Users** tab.
4. Backup: `make backup` (a daily cron is recommended). Retention period: set `RETENTION_DAYS=365` and run `make retention` (it only counts first; to delete, use `python -m docproc.retention --uygula`, where `--uygula` means "apply").

## What to know for the first trial with real data

- **The mock model cannot read real documents.** For a trial with real invoices/e-mails, `LLM_PROVIDER` must be a real provider; otherwise the results are meaningless.
- **Data privacy:** PDF content goes to the provider unmasked (personal data is masked in e-mails). For confidential documents, a local model or a provider contract is needed.
- No e-mail is sent automatically; replies wait for human approval as drafts.

## Still missing (to be prioritized with real user feedback)

- There is no trained/measured support for domestic Turkish e-Fatura (Turkish, VAT/withholding line items); the current dataset is foreign commercial invoices / proformas / packing lists.
- There is no purchase order ↔ invoice ↔ packing list matching, no alert for deviation from the agreed price, no due-date calendar, no supplier card, no quote comparison.
- There is no 2FA and no password-reset e-mail.
- There is no accuracy measured with a real team, real data and a real model; the current numbers are on synthetic data.
- No load test was done.
