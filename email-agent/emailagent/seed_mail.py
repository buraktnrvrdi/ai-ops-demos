"""Örnek e-postaları yerel Mailpit'e SMTP ile gönderir (``make seed-mail``).

    python -m emailagent.seed_mail [--temizle] [--orijinal-tarih]

Yalnızca yerel test sunucusuna (varsayılan localhost:1025) gönderir; e-postalar dışarı çıkmaz.
Varsayılan olarak tarih başlıkları "bugün"e yayılır ki günlük özet anlamlı olsun.
"""

from __future__ import annotations

import argparse
import json
import smtplib
import urllib.request
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "sample-data"
TZ = ZoneInfo("Europe/Istanbul")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "mailpit"}


def spread_times(count: int, now: datetime) -> list[datetime]:
    """E-postaları bugünün içinde kalacak şekilde son 8 saate (gece yarısından sonraysa daha kısa
    bir aralığa) yayar; böylece günlük özet hepsini "bugün" olarak görür."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    window = max(min(timedelta(hours=8), now - midnight - timedelta(seconds=30)), timedelta(seconds=0))
    start = now - window
    step = window / max(count, 1)
    return [start + step * i for i in range(count)]


def build_messages(emails: list[dict], keep_dates: bool, now: datetime) -> list[EmailMessage]:
    messages = []
    times = spread_times(len(emails), now)
    for i, e in enumerate(emails):
        msg = EmailMessage()
        msg["From"] = e["from"]
        msg["To"] = e["to"]
        msg["Subject"] = e["subject"]
        msg["Message-ID"] = e["message_id"]
        when = datetime.fromisoformat(e["received_at"]).replace(tzinfo=TZ) if keep_dates else times[i]
        msg["Date"] = format_datetime(when)
        msg.set_content(e["body"])
        for att in e["attachments"]:
            data = (SAMPLES / att["source_document"]).read_bytes()
            msg.add_attachment(data, maintype="application", subtype="pdf", filename=att["filename"])
        messages.append(msg)
    return messages


def main() -> None:
    ap = argparse.ArgumentParser(description="Örnek e-postaları yerel Mailpit'e gönderir.")
    ap.add_argument("--smtp-host", default="localhost")
    ap.add_argument("--smtp-port", type=int, default=1025)
    ap.add_argument("--api", default="http://localhost:8025", help="Mailpit HTTP adresi (temizlik için)")
    ap.add_argument("--temizle", action="store_true", help="önce Mailpit'teki tüm e-postaları sil")
    ap.add_argument("--orijinal-tarih", action="store_true", help="veri setindeki tarihleri koru")
    args = ap.parse_args()

    if args.smtp_host not in LOCAL_HOSTS:
        raise SystemExit("Güvenlik: yalnızca yerel Mailpit'e gönderilebilir (localhost/mailpit).")
    emails = json.loads((SAMPLES / "emails" / "emails.json").read_text(encoding="utf-8"))
    if args.temizle:
        req = urllib.request.Request(f"{args.api}/api/v1/messages", method="DELETE")
        # Yerel adres: sistem proxy ayarları (macOS) devre dışı bırakılır
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        opener.open(req, timeout=10).close()
        print("Mailpit gelen kutusu temizlendi.")
    messages = build_messages(emails, args.orijinal_tarih, datetime.now(TZ))
    with smtplib.SMTP(args.smtp_host, args.smtp_port, timeout=10) as smtp:
        for msg in messages:
            smtp.send_message(msg)
    with_att = sum(1 for e in emails if e["attachments"])
    print(f"{len(messages)} e-posta Mailpit'e gönderildi ({with_att} tanesi PDF ekli).")


if __name__ == "__main__":
    main()
