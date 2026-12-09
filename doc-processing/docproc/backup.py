"""Yedek: veritabanları, yüklenen PDF'ler ve yanıt taslakları tek bir ``.tar.gz`` dosyasında.

    python -m docproc.backup                       # data/yedekler/yedek-YYYYAAGG-SSDDSS.tar.gz
    python -m docproc.backup --hedef /mnt/yedek --sakla 14

SQLite veritabanları, uygulama çalışırken bile tutarlı kopyalanır (``sqlite3`` yedekleme API'si).
**Yedek gerçek veri içerir:** erişimi kısıtlı bir yerde saklayın, depoya koymayın, uzun süre tutmayın
(``--sakla`` eski yedekleri siler). Geri yükleme: uygulamayı durdurun, arşivi ``data/`` üzerine açın.
"""

from __future__ import annotations

import argparse
import sqlite3
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from emailagent.settings import EmailSettings

from .settings import Settings


def _sqlite_path(url: str) -> Path | None:
    if url.startswith("sqlite:///") and ":memory:" not in url:
        path = Path(url.removeprefix("sqlite:///"))
        return path if path.exists() else None
    return None


def make_backup(settings: Settings, email_settings: EmailSettings, target: Path, keep: int = 14) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = target / f"yedek-{stamp}.tar.gz"
    with tempfile.TemporaryDirectory() as tmp, tarfile.open(archive, "w:gz") as tar:
        for name, url in (("app.db", settings.database_url), ("email.db", email_settings.database_url)):
            src = _sqlite_path(url)
            if src is None:
                continue  # PostgreSQL vb.: kendi araçlarıyla (pg_dump) yedeklenir
            copy = Path(tmp) / name
            with sqlite3.connect(src) as source, sqlite3.connect(copy) as dest:
                source.backup(dest)
            tar.add(copy, arcname=name)
        for folder, arc in ((settings.upload_dir, "uploads"), (email_settings.draft_dir, "taslaklar")):
            if folder.exists():
                tar.add(folder, arcname=arc)
    archive.chmod(0o600)  # yalnızca sahibi okuyabilsin
    for old in sorted(target.glob("yedek-*.tar.gz"))[:-keep] if keep > 0 else []:
        old.unlink()
    return archive


def main() -> int:
    ap = argparse.ArgumentParser(description="Veritabanı + yüklenen dosyaların yedeğini alır.")
    ap.add_argument("--hedef", type=Path, default=Path("data/yedekler"))
    ap.add_argument("--sakla", type=int, default=14, help="en yeni kaç yedek tutulsun (0 = hepsi)")
    args = ap.parse_args()
    archive = make_backup(Settings.from_env(), EmailSettings.from_env(), args.hedef, args.sakla)
    size = archive.stat().st_size // 1024
    print(f"Yedek alındı: {archive} ({size} KB). Gerçek veri içerir; güvenli saklayın.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
