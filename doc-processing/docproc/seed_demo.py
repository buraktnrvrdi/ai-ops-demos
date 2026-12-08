"""Konteyner açılışında demo verisini yükler (``DEMO_AUTOSEED=1`` ile ``deploy/start.sh`` çağırır).

    python -m docproc.seed_demo

Ücretsiz barındırma katmanlarında disk geçicidir; konteyner yeniden başlayınca panel boş açılırdı.
Bu betik 30 örnek belgeyi ve 60 örnek e-postayı yükler (e-posta servisini süreç içinde çağırır, HTTP hız
sınırına takılmaz; her zaman mock sağlayıcıyla). Tekrar çalıştırılması zararsızdır.
"""

from __future__ import annotations

import sys

from shared.llm import LLMClient, get_llm

from .db import make_session_factory
from .integrations import ServiceUnavailable
from .localagent import InProcessEmailAgent
from .sampleload import load_sample_documents, load_sample_emails
from .settings import Settings


def run(settings: Settings, email_client, llm: LLMClient) -> tuple[int, int]:
    """(yeni belge, yeni e-posta) sayısını döner."""
    _, SessionLocal = make_session_factory(settings.database_url)
    with SessionLocal() as session:
        docs = load_sample_documents(session, settings, llm)
        emails = load_sample_emails(session, settings, email_client, llm)
    return docs, emails


def main() -> int:
    from . import mock_llm  # noqa: F401  (mock işleyiciyi kaydeder)

    settings = Settings.from_env()
    llm = get_llm("mock")  # örnek veri her zaman mock ile: açılışta gerçek model kotası harcanmaz
    try:
        docs, emails = run(settings, InProcessEmailAgent(llm=llm), llm)
    except ServiceUnavailable as exc:
        print(f"Demo verisi yüklenemedi: {exc}", file=sys.stderr)
        return 1
    print(f"Demo verisi yüklendi: {docs} belge, {emails} e-posta.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
