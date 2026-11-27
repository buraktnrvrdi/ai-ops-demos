"""Tek komutluk demo: örnekleri üretir (yoksa), demo veritabanını sıfırlar, her şeyi işler.

    python -m docproc.demo            (``make demo``)

Yapılandırılmış DATABASE_URL tablolarını sıfırlar ve UPLOAD_DIR/*.pdf dosyalarını siler; yalnızca
demo veritabanıyla kullanın (varsayılan ``./data/app.db``).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from shared.llm import get_llm

from .db import Base, make_session_factory
from .service import ingest_pdf, stats
from .settings import Settings

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "sample-data"


def _ensure_samples() -> None:
    if list((SAMPLES / "documents").glob("*.pdf")):
        return
    spec = importlib.util.spec_from_file_location("sample_generate", SAMPLES / "generate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.generate(SAMPLES)


def main() -> None:
    from . import mock_llm  # noqa: F401  (mock işleyiciyi kaydeder)

    settings = Settings.from_env()
    _ensure_samples()
    engine, SessionLocal = make_session_factory(settings.database_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    if settings.upload_dir.exists():
        for old in settings.upload_dir.glob("*.pdf"):
            old.unlink()

    llm = get_llm()
    print(f"Sağlayıcı: {llm.name}\n")
    with SessionLocal() as session:
        for pdf in sorted((SAMPLES / "documents").glob("*.pdf")):
            doc = ingest_pdf(session, settings.upload_dir, pdf.read_bytes(), pdf.name, llm, "demo")
            conf = f"{doc.overall_confidence:.2f}" if doc.overall_confidence is not None else " -- "
            print(f"  #{doc.id:<3} {pdf.name:<38} {doc.source or '-':<6} conf={conf}  {doc.status}")
        s = stats(session)
    print(
        f"\nİşlenen: {s['processed']}  otomatik onay: {s['auto_approved']} "
        f"(%{s['auto_approval_rate'] * 100:.0f})  inceleme bekleyen: {s['pending_review']}  "
        f"işlenemeyen: {s['failed']}"
    )
    print("\nSıradaki adım: `make run` ve http://localhost:8000 (token: .env içindeki API_TOKEN)")


if __name__ == "__main__":
    main()
