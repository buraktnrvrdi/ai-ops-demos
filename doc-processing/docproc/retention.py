"""Saklama süresi: belirlenen günden eski belge ve e-posta kayıtlarını siler (KVKK/veri minimizasyonu).

    python -m docproc.retention                 # yalnızca ne silineceğini sayar (güvenli varsayılan)
    python -m docproc.retention --uygula        # gerçekten siler (geri alınamaz)
    python -m docproc.retention --gun 90        # süreyi komutla ver; yoksa RETENTION_DAYS kullanılır

Süre 0/boşsa hiçbir şey yapılmaz. Süresi dolan oturumlar da temizlenir. Zamanlanmış çalıştırmak için
sunucunuzun cron'una ekleyin; önce birkaç kez ``--uygula`` olmadan çalıştırıp sayıları kontrol edin.
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime

from sqlalchemy import delete

from emailagent import service as email_service
from emailagent.db import make_session_factory as make_email_sessions
from emailagent.settings import EmailSettings

from . import service
from .db import UserSession, make_session_factory
from .settings import Settings


def run(settings: Settings, email_settings: EmailSettings, days: int, *, apply: bool) -> dict:
    result = {"gun": days, "uygulandi": apply, "belge": 0, "eposta": 0, "oturum": 0}
    if days <= 0:
        return result
    _, DocSessions = make_session_factory(settings.database_url)
    with DocSessions() as s:
        result["belge"] = service.purge_older_than(s, settings.upload_dir, days, dry_run=not apply)
        if apply:
            result["oturum"] = s.execute(
                delete(UserSession).where(UserSession.expires_at < datetime.now(UTC))
            ).rowcount
            s.commit()
    _, MailSessions = make_email_sessions(email_settings.database_url)
    with MailSessions() as s:
        result["eposta"] = email_service.purge_older_than(s, days, dry_run=not apply)
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Saklama süresi dolan kayıtları siler.")
    ap.add_argument(
        "--gun", type=int, default=None, help="bu günden eski kayıtlar (varsayılan: RETENTION_DAYS)"
    )
    ap.add_argument("--uygula", action="store_true", help="gerçekten sil (yoksa yalnızca sayar)")
    args = ap.parse_args()
    settings = Settings.from_env()
    days = args.gun if args.gun is not None else settings.retention_days
    if days <= 0:
        print("Saklama süresi tanımlı değil (RETENTION_DAYS=0): hiçbir şey yapılmadı.")
        return 0
    r = run(settings, EmailSettings.from_env(), days, apply=args.uygula)
    verb = "silindi" if args.uygula else "silinecek (önizleme; gerçekten silmek için --uygula)"
    print(f"{days} günden eski: {r['belge']} belge, {r['eposta']} e-posta {verb}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
