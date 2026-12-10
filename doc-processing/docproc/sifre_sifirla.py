"""Tek kullanımlık şifre belirleme/sıfırlama bağlantısı üretir (müşteri şifresini unuttuğunda).

    python -m docproc.sifre_sifirla                  # tek kullanıcı varsa onun için
    python -m docproc.sifre_sifirla --kullanici ad   # birden çok kullanıcı varsa seçerek

Bağlantı 24 saat geçerli ve bir kez kullanılabilir; müşteriye siz iletirsiniz. Müşterinin şifresini görmez,
verisine dokunmazsınız. Docker: ``make prod-sifre-sifirla``. Sistem e-posta göndermez.
"""

from __future__ import annotations

import argparse
import sys

from . import accounts
from .db import make_session_factory
from .settings import Settings


def run(settings: Settings, username: str | None) -> str:
    """Bağlantıyı döndürür; kullanıcı belirlenemezse ``SystemExit`` fırlatır."""
    with make_session_factory(settings.database_url)[1]() as session:
        users = [u for u in accounts.list_users(session) if u.active]
        if username:
            users = [u for u in users if u.username == username.strip().lower()]
        if not users:
            raise SystemExit("Etkin kullanıcı bulunamadı (kurulum henüz yapılmamış olabilir).")
        if len(users) > 1:
            names = ", ".join(u.username for u in users)
            raise SystemExit(f"Birden çok kullanıcı var, --kullanici ile seçin: {names}")
        raw = accounts.create_reset(session, users[0])
        base = settings.public_base_url or "http://localhost:8000"
        return f"{base}/sifre-sifirla/{raw}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--kullanici", help="kullanıcı adı (yalnızca birden çok kullanıcı varsa gerekir)")
    args = ap.parse_args(argv)
    link = run(Settings.from_env(), args.kullanici)
    print(f"\nŞifre belirleme bağlantısı (24 saat geçerli, tek kullanımlık):\n\n  {link}\n", file=sys.stdout)
    print("Bağlantıyı yalnızca hesabın sahibine iletin.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
