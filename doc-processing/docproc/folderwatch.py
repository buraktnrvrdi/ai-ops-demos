# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Klasör izleme ve ZIP açma: ``WATCH_DIR`` içine bırakılan PDF/e-Fatura XML/ZIP dosyaları kendiliğinden işlenir.

Akış: dosya yazılması bitince (son değişikliği ``SETTLE_SECONDS`` önce) okunur, işlenir ve
``islendi/`` (başarılı) ya da ``hata/`` (PDF değil, çok büyük, işlenemedi) klasörüne taşınır.
Dosya adının önüne zaman damgası eklenir; aynı ad iki kez gelirse ezilmez.

Güvenlik: ZIP içinden yalnızca ``%PDF-`` ile başlayan ``.pdf`` ve e-Fatura olan ``.xml`` dosyaları okunur; ad yalnızca
etiket olarak tutulur (yol çıkışı yok); girdi sayısı, tek dosya ve toplam boyut sınırlıdır (zip bombası).
"""

from __future__ import annotations

import io
import logging
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from shared.llm import LLMClient

from . import service
from .settings import MAX_UPLOAD_BYTES

log = logging.getLogger("docproc.watch")

SETTLE_SECONDS = 3
ZIP_MAX_ENTRIES = 100
ZIP_MAX_TOTAL_BYTES = 300 * 1024 * 1024
DONE_DIR, ERROR_DIR = "islendi", "hata"


class ZipError(ValueError):
    pass


def pdfs_from_zip(data: bytes) -> tuple[list[tuple[str, bytes]], list[str]]:
    """ZIP içindeki PDF ve e-Fatura XML'lerini (ad, bayt) olarak döndürür; atlananların nedenlerini de."""
    out: list[tuple[str, bytes]] = []
    skipped: list[str] = []
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ZipError("ZIP dosyası açılamadı (bozuk).") from exc
    with zf:
        infos = [
            i for i in zf.infolist() if not i.is_dir() and not Path(i.filename).name.startswith(("._", "."))
        ]
        infos = [i for i in infos if not i.filename.startswith("__MACOSX/")]
        if len(infos) > ZIP_MAX_ENTRIES:
            skipped.append(f"ZIP'te {len(infos)} dosya var; ilk {ZIP_MAX_ENTRIES} tanesi okunur.")
            infos = infos[:ZIP_MAX_ENTRIES]
        total = 0
        for info in infos:
            name = Path(info.filename).name
            if not name.lower().endswith((".pdf", ".xml")):
                skipped.append(f"{name}: PDF veya e-Fatura değil, atlandı.")
                continue
            if info.file_size > MAX_UPLOAD_BYTES:
                skipped.append(f"{name}: {MAX_UPLOAD_BYTES // 1024 // 1024} MB sınırını aşıyor.")
                continue
            total += info.file_size
            if total > ZIP_MAX_TOTAL_BYTES:
                skipped.append("ZIP'in açılmış toplam boyutu sınırı aştı; kalanı atlandı.")
                break
            with zf.open(info) as fh:
                blob = fh.read(MAX_UPLOAD_BYTES + 1)  # bildirilen boyuta güvenme: gerçek okumayı da sınırla
            if len(blob) > MAX_UPLOAD_BYTES:
                skipped.append(f"{name}: {MAX_UPLOAD_BYTES // 1024 // 1024} MB sınırını aşıyor.")
            elif service.file_kind(blob) is None:
                skipped.append(f"{name}: geçerli bir PDF veya e-Fatura değil.")
            else:
                out.append((name, blob))
    return out, skipped


def is_zip(name: str | None, data: bytes) -> bool:
    return bool(name and name.lower().endswith(".zip")) or data[:4] == b"PK\x03\x04"


@dataclass
class ScanResult:
    processed: int = 0
    failed: int = 0
    skipped: int = 0
    messages: list[str] = field(default_factory=list)


def _move(path: Path, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = folder / f"{stamp}_{path.name}"
    n = 1
    while dest.exists():
        dest = folder / f"{stamp}_{n}_{path.name}"
        n += 1
    shutil.move(str(path), str(dest))


def scan(
    watch_dir: Path,
    session: Session,
    upload_dir: Path,
    llm: LLMClient,
    *,
    now: float | None = None,
    budget_check=None,
) -> ScanResult:
    """Klasördeki hazır dosyaları işler. ``budget_check()`` bir neden döndürürse tarama durur (dosyalar kalır)."""
    res = ScanResult()
    if not watch_dir.is_dir():
        return res
    now = now or time.time()
    for path in sorted(watch_dir.iterdir()):
        if not path.is_file() or path.name.startswith("."):
            continue
        if path.suffix.lower() not in (".pdf", ".xml", ".zip"):
            continue
        try:
            if now - path.stat().st_mtime < SETTLE_SECONDS:
                continue  # hâlâ yazılıyor olabilir
            if budget_check and (reason := budget_check()):
                res.messages.append(reason)
                break
            if path.stat().st_size > ZIP_MAX_TOTAL_BYTES:
                raise ZipError("Dosya çok büyük.")
            data = path.read_bytes()
            if path.suffix.lower() == ".zip" or is_zip(path.name, data):
                files, skipped = pdfs_from_zip(data)
                res.messages.extend(skipped)
                res.skipped += len(skipped)
            else:
                if len(data) > MAX_UPLOAD_BYTES:
                    raise ZipError(f"Dosya {MAX_UPLOAD_BYTES // 1024 // 1024} MB sınırını aşıyor.")
                if service.file_kind(data) is None:
                    raise ZipError("Geçerli bir PDF veya e-Fatura değil.")
                files = [(path.name, data)]
            if not files:
                raise ZipError("İşlenecek PDF veya e-Fatura bulunamadı.")
            failed_here = 0
            for name, blob in files:
                doc = service.ingest_file(
                    session,
                    upload_dir,
                    blob,
                    name,
                    llm,
                    actor="klasor-izleme",
                    source_ref=f"klasor:{path.name}"[:200],
                )
                if doc.status == "failed":
                    failed_here += 1
                    res.failed += 1
                else:
                    res.processed += 1
            _move(path, watch_dir / (ERROR_DIR if failed_here == len(files) else DONE_DIR))
        except (ZipError, OSError) as exc:
            log.warning("izlenen dosya işlenemedi (%s): %s", path.name, exc)
            res.failed += 1
            res.messages.append(f"{path.name}: {exc}")
            try:
                _move(path, watch_dir / ERROR_DIR)
            except OSError:
                pass
    return res
