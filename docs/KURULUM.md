# Production install (one server, Docker)

A single server runs everything: the panel and the e-mail service behind **HTTPS** (Caddy, certificates are issued and renewed
automatically), **PostgreSQL**, and a **daily backup** container. Nothing except ports 80 and 443 is reachable from the internet.
This is separate from the demo setup (`docker-compose.yml`, with Mailpit and n8n): in production the real mailbox is read over
IMAP instead (see [OZELLIKLER.md](OZELLIKLER.md#real-inbox-imap)).

## What you need

* A Linux server (2 GB RAM is enough) with Docker and the Compose plugin, ports 80/443 open.
* A domain name whose **A record points at the server** (Let's Encrypt must reach it on port 80).
* An LLM key (Gemini has a free tier; **never run production with `LLM_PROVIDER=mock`**, it cannot read real documents).
* Optional: an IMAP mailbox (an app password for Gmail/Outlook).

## Install

```bash
git clone https://github.com/buraktnrvrdi/ai-ops-demos && cd ai-ops-demos
cp .env.prod.example .env.prod      # then edit it; the file is git-ignored
make prod-up                        # builds the image and starts everything
make prod-status                    # all services should be "healthy"
```

Fill in at least `DOMAIN`, `POSTGRES_PASSWORD` (letters and digits only, it goes into a URL: `openssl rand -hex 24`), `API_TOKEN`
(`openssl rand -hex 32`) and the LLM key. The shared demo password mode is off: production always uses user accounts, secure
cookies and the proxy headers from Caddy.

### Handing the system to a customer (one installation per customer)

**Shortcut:** on the customer's server run `GEMINI_API_KEY=... make yeni-musteri ALAN=deniz.example.com` (or
`python3 deploy/yeni_musteri.py --alan-adi deniz.example.com --baslat`). It generates `.env.prod` with random
database/service secrets (never printed, file mode 600, never overwritten), starts the stack and prints the URL and setup code to
send. Provider keys and the mailbox password are read from the environment or a hidden prompt, never from command-line flags. The manual
steps below do the same thing by hand.

Leave `ADMIN_PASSWORD` and `COMPANY_NAME` empty. You never create the customer's account and never learn their password:

1. After `make prod-up`, run `make prod-kurulum-kodu`. It prints a **one-time setup code** (`=== KURULUM KODU ===`) from the server log.
2. Send the customer `https://<DOMAIN>/kurulum` and the code. The code is not the `API_TOKEN` (that service secret stays with you).
3. The customer fills in the company, the reply signature and their own password. The code stops working once setup is complete
   (and after 10 wrong attempts it is replaced by a new one; a restart before setup also prints a new one).
4. **Forgotten password:** run `make prod-sifre-sifirla` on the server. It prints a single-use link (valid 24 h) that you send to the
   customer; they choose a new password and all old sessions are closed. A new link replaces the previous one.

**Two-step verification:** each user can turn it on under *Settings → My account and security* (authenticator app + 10 one-time
recovery codes; every sign-in attempt is listed there). If a customer loses the phone **and** the recovery codes, run
`make prod-2fa-kapat` on the server: it turns verification off (the password is untouched) and the customer can turn it on again.

The **Users** menu (admin / reviewer / viewer) is hidden for single-user installs; set `TEAM_ENABLED=1` to show it.

### Local model: data never leaves the server

For customers who do not want documents and e-mails sent to Google/OpenAI/Anthropic, the AI can run **on the same server**
with [Ollama](https://ollama.com). Nothing is sent to an external AI provider and no API key is needed.

```bash
make yeni-musteri ALAN=deniz.example.com SAGLAYICI=ollama      # writes .env.prod, starts, downloads the models
```

Or by hand in `.env.prod`: `LLM_PROVIDER=ollama`, `COMPOSE_PROFILES=yerel` (starts the `ollama` service, not published to the
internet), `LLM_MODEL=qwen2.5:7b`, `LLM_VISION_MODEL=qwen2.5vl:7b`, `LLM_TIMEOUT=600`, `AI_TIMEOUT=900`, then `make prod-up` and
**once** `make prod-model-indir` (several GB; kept in the `ollama` volume across restarts and updates).

* **Hardware.** At least 16 GB RAM and ~15 GB free disk for the two default models. Without a GPU, one e-mail or invoice
  can take from tens of seconds to several minutes; a server with an NVIDIA GPU (8 GB+ VRAM) answers in seconds and can run a
  bigger, more accurate model (`--model qwen2.5:14b`). For the GPU, add to the `ollama` service in `docker-compose.prod.yml`:
  `deploy: {resources: {reservations: {devices: [{driver: nvidia, count: all, capabilities: [gpu]}]}}}` (needs the NVIDIA
  Container Toolkit on the host).
* **Scanned documents** (images) go to `LLM_VISION_MODEL`. If it is empty, a scanned document is not guessed: it fails with a
  clear message and waits for a person.
* **Accuracy** of small local models is lower than the large hosted ones. Run the accuracy report (*Settings → Accuracy*)
  on the customer's own documents during the pilot before promising numbers.
* The panel's *Settings → System* page states which mode is active ("local model: contents never leave this server").
* Semantic search in the knowledge base is optional: `OLLAMA_EMBED_MODEL=nomic-embed-text` (and `make prod-model-indir`).
  Without it, keyword search is used.

## What is protected

| Topic | How |
|---|---|
| Exposure | Only Caddy publishes ports (80/443). PostgreSQL, the e-mail service and the backup container have no published ports. |
| HTTPS | Automatic certificate, HTTP redirects to HTTPS, HSTS, `X-Frame-Options: DENY`, `nosniff`. |
| Database | PostgreSQL 16 on a named volume (`pgdata`); the panel uses database `app`, the e-mail service `email`. |
| Files | Uploaded PDFs and reply drafts live on the `appdata` volume. |
| Health | Every service has a healthcheck; dependants wait for a healthy database; containers restart on failure. |
| Logs | Rotated (10 MB x 5 per container). |

## Backups

The `backup` container writes `backups/yedek-YYYYMMDD-HHMMSS.tar` (both databases via `pg_dump`, plus uploaded files) every day at
`BACKUP_AT` (server time, default 03:30) and keeps the newest `BACKUP_KEEP` (default 14). Each backup is verified right after it is
written (`pg_restore --list`); the backup container turns **unhealthy** if no backup succeeded in 36 hours (`make prod-status`).
Take one now with `make prod-backup`.

**Backups contain real data** (file mode 600). They live on the same server, so **copy them off the server** (a second machine,
object storage, `rclone`/`rsync` from a cron job) or a lost disk loses both the data and the backups. Delete old ones according to
your retention policy.

### Restore (replaces all current data)

```bash
docker compose --env-file .env.prod -f docker-compose.prod.yml stop doc-processing email-agent backup caddy
docker compose --env-file .env.prod -f docker-compose.prod.yml --profile restore run --rm restore /backups/yedek-YYYYMMDD-HHMMSS.tar
docker compose --env-file .env.prod -f docker-compose.prod.yml up -d
```

The restore script checks the archive first and touches nothing if it is damaged. **Test a restore on a spare machine once** before
you depend on it.

## Updating

```bash
make prod-update      # git pull, backup, rebuild, restart
```

Schema changes are applied automatically at start (new columns are added to existing tables).

## Using an existing PostgreSQL instead

Leave out the `postgres` service and set `DATABASE_URL` and `EMAIL_DATABASE_URL` (for example
`postgresql://user:pass@host:5432/app`; `postgres://` also works) in the compose file. Create two empty databases first.
Back them up with your provider's tools; the `backup` container only handles the bundled instance.

## Tested

`tests/test_postgres.py` runs the document and e-mail flows, the style profile, the mailbox state, schema upgrades and a concurrent
start against a real PostgreSQL (CI starts one). The compose stack was brought up end to end on a laptop (HTTPS, login, upload,
backup, deliberate data loss, restore, data back). **Not verified:** a public domain with a real Let's Encrypt certificate (the
local test used Caddy's internal certificate for `localhost`), load, and a multi-server setup.

## Not included (yet)

* Two-factor login and e-mail based password reset (an admin can reset a password from the **Users** tab).
* Automatic off-server backup copies, monitoring/alerting beyond the health status, high availability.
* A single panel instance only: the background worker (mailbox polling, export queue) must not run twice.
