# Live demo: publishing the project online

Goal: a recruiter or curious visitor can click a link and try the panel **without installing Docker**. For this, the panel and the e-mail service run **in a single container**; there is no Mailpit or n8n (sample data is loaded directly).

| | Live demo (single container) | Full setup (`make up`) |
|---|---|---|
| Services | panel + e-mail service | + Mailpit + n8n |
| Sample data | automatic at startup, repeatable with a button | `seed-mail` + n8n processes every minute |
| AI | mock (no key, free) | mock, OpenAI, Anthropic, Gemini, Ollama |
| Purpose | one-click trial | the entire real flow |

<table>
<tr>
<td width="50%"><img src="ekran-goruntuleri/10-canli-demo-giris.png" alt="Live demo login screen"><br><b>Login:</b> warning banner and the public demo password.</td>
<td width="50%"><img src="ekran-goruntuleri/11-canli-demo-sistem.png" alt="Live demo system page"><br><b>System:</b> Mailpit/n8n are off in this demo; usage limits and the address the limiter sees.</td>
</tr>
</table>

## Option 1: Render (recommended, has a free tier)

[render.yaml](../render.yaml) in the repo is ready.

1. Create an account at https://render.com (you can sign in with GitHub).
2. Choose **New → Blueprint**, pick this repo (`ai-ops-demos`); Render reads `render.yaml`.
3. Check that the plan is **Free** and click **Apply**. The first build takes a few minutes.
4. When finished it gives an address like `https://operasyon-paneli-demo-xxxx.onrender.com`. Open it and log in with the password in the hint on the login screen (`demo`).
5. After logging in, look at the "Sınırlayıcı sizi şu adresle görüyor" ("The limiter sees you as this address") line on the **Sistem ve demo** page: if your real IP is not shown, increase `TRUST_PROXY_HOPS` on Render (the value that worked on Render is `3`; with `2` a Cloudflare address was shown).

Free-tier notes: the service sleeps after 15 minutes idle and the first request takes ~30-60 s; the disk is ephemeral and the sample data is reloaded on every wake-up (3-4 s). This is the desired behavior for this demo: everything uploaded is deleted on its own.

## Option 2: Your own server / another platform (Fly.io, Railway, VPS)

The single image runs anywhere; it listens on `PORT` if the platform provides it, otherwise 8000:

```bash
docker build -t operasyon-paneli .
docker run -p 8000:8000 \
  -e API_TOKEN=demo -e DEMO_MODE=1 -e DEMO_AUTOSEED=1 -e DEMO_PASSWORD_HINT=demo \
  -e LLM_PROVIDER=mock -e RATE_LIMIT_PER_MINUTE=30 \
  operasyon-paneli
```

If you are behind a reverse proxy (almost every platform), also set `TRUST_PROXY=1`.

## Protections of the public demo

- **Synthetic data only.** Every page has a warning banner: "do not upload real documents or personal data". Uploaded files are visible to everyone.
- **Mock model.** No key, no quota/billing risk. Sample data is loaded at startup and with the button **always with the mock**, even if a real model is selected.
- **No e-mail is sent.** That is the system's design anyway; there is no Mailpit either.
- **Rate limit:** operations that call the LLM (upload, e-mail analysis) are limited to 30 per minute per IP. Beyond that, `429`.
- **Storage limit:** when uploaded PDFs reach `DEMO_MAX_UPLOAD_TOTAL_MB` (200 MB) in total, a new upload returns `507`; it is cleared when the container restarts.
- **The e-mail service is not exposed:** it is reachable only from inside the container (`127.0.0.1`); the only port exposed is the panel's.
- **Failed-login lockout:** after 10 failed attempts per minute from an IP, that IP is temporarily rejected. Since the password is public anyway, this is not security but a slowdown against malicious automation.

## Honest limits

- **Not verified:** `render.yaml` (Blueprint) has **not been tried** on Render; the live demo runs as a manually created Web Service. The same image was run and tested in Docker with `PORT` provided like a platform would (startup, sample data, rate limit, login lockout, restart); Render-specific names and behaviors (e.g. `TRUST_PROXY_HOPS`, first deploy time) should be checked on the first deployment.
- **Real IP:** the rate limit reads the IP the proxy appended to the `X-Forwarded-For` list **from the right** (forged values on the left are useless). If there are several proxies in front of the platform (e.g. CDN + platform), the value must be increased: on Render's free tier the real IP was seen with `TRUST_PROXY_HOPS=3` (with 1 and 2 a proxy address is shown); if it is wrong, everyone appears with a single IP and the rate limit throttles everyone together. The "sees you as this address" line on the System page exists to verify this.
- **One process, one copy:** the rate limit is in memory; it is not shared across several replicas or with `--workers`.
- **No authentication:** everyone sees and changes the same data with the same password (approving documents, editing drafts). This is a demo, not a multi-user product.
- **No load test was done.** The behavior of the free tier's CPU/memory limits under many concurrent visitors is unknown.
- For a **live demo with a real model** (e.g. Gemini), set `LLM_PROVIDER` and the key and **always** set `LLM_DAILY_CALL_LIMIT`/`LLM_DAILY_TOKEN_LIMIT`; this has not been tried live in this version.
