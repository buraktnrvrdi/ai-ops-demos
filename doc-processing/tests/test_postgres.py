"""PostgreSQL ile uçtan uca duman testi (üretim veritabanı). ``TEST_POSTGRES_URL`` yoksa atlanır.

    docker run -d --rm -p 55432:5432 -e POSTGRES_PASSWORD=test postgres:16-alpine
    TEST_POSTGRES_URL=postgresql://postgres:test@localhost:55432 pytest doc-processing/tests/test_postgres.py

SQLite'ta görünmeyen farkları yakalar: saat dilimli zamanlar, boolean varsayılanları, tür katılığı, eşzamanlı tablo
yaratma ve eski şemaya sütun ekleme.
"""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text

BASE = os.environ.get("TEST_POSTGRES_URL", "")
pytestmark = pytest.mark.skipif(not BASE, reason="TEST_POSTGRES_URL tanımlı değil")

from docproc import companies, mailbox, outbox, service  # noqa: E402
from docproc.app import create_app  # noqa: E402
from docproc.db import Document, MailboxState, make_session_factory  # noqa: E402
from docproc.localagent import InProcessEmailAgent  # noqa: E402
from docproc.settings import Settings  # noqa: E402
from emailagent import service as email_service  # noqa: E402
from emailagent.db import EmailLog  # noqa: E402
from emailagent.db import make_session_factory as email_factory  # noqa: E402
from emailagent.schemas import StyleSampleIn  # noqa: E402
from emailagent.settings import EmailSettings  # noqa: E402
from shared.dburl import normalize_url  # noqa: E402
from shared.llm import get_llm  # noqa: E402

DOCS = Path(__file__).resolve().parents[2] / "sample-data" / "documents"
TOKEN = "pg-token"


def fresh_db(name: str) -> str:
    admin = create_engine(normalize_url(f"{BASE}/postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    return f"{BASE}/{name}"


class Agent(InProcessEmailAgent):
    """Panelin bütün sayfaları için gereken okuma uçları."""

    def stats(self):
        with self._sessions() as session:
            return email_service.stats(session)

    def digest(self, tarih=None):
        with self._sessions() as session:
            return email_service.build_digest(session, __import__("datetime").date.today())

    def emails(self, **_):
        with self._sessions() as session:
            return [email_service.email_row(e) for e in email_service.recent_emails(session)]


@pytest.fixture
def stack(tmp_path):
    app_url, mail_url = fresh_db("t_app"), fresh_db("t_email")
    settings = Settings(app_url, tmp_path / "up", TOKEN)
    esettings = EmailSettings(api_token=TOKEN, database_url=mail_url, draft_dir=tmp_path / "taslak")
    agent = Agent(esettings, get_llm("mock"))
    app = create_app(settings, llm=get_llm("mock"), email_client=agent)
    client = TestClient(app, follow_redirects=False)
    client.post("/login", data={"token": TOKEN})
    return client, settings, esettings, agent


def test_url_is_normalized_for_the_psycopg_driver():
    assert normalize_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalize_url("sqlite:///x.db") == "sqlite:///x.db"


def test_documents_flow_on_postgres(stack):
    client, settings, _, _ = stack
    _, sf = make_session_factory(settings.database_url)
    pdfs = sorted(DOCS.glob("*.pdf"))[:6]
    with sf() as session:
        docs = [
            service.ingest_pdf(session, settings.upload_dir, p.read_bytes(), p.name, get_llm("mock"), "test")
            for p in pdfs
        ]
        first = docs[0]
        service.approve(session, first, "test")
        companies.relink_documents(session)
        session.commit()
        assert session.scalar(select(Document).where(Document.id == first.id)).status in (
            "approved",
            "auto_approved",
        )
    for path in (
        "/",
        "/ozet",
        "/sistem",
        "/firmalar",
        "/ogrenilen",
        "/entegrasyonlar",
        "/export.json",
        f"/documents/{first.id}",
    ):
        r = client.get(path)
        assert r.status_code in (200, 307, 303), (path, r.status_code, r.text[:200])
    r = (
        client.get("/export.xlsx")
        if client.get("/export.xlsx").status_code != 404
        else client.get("/export.json")
    )
    assert r.status_code == 200


def test_email_flow_style_and_stats_on_postgres(stack):
    _, _, esettings, agent = stack
    payload = {
        "message_id": "pg-1@x", "subject": "Fiyat teklifi", "body": "Merhaba, 200 koli makarna için fiyat rica ederiz.",
        "sender": "Ali Veli <ali@atlas.example>", "received_at": "2026-12-01T10:00:00+03:00", "account": "alim@firmam.example",
    }  # fmt: skip
    _, sf = email_factory(esettings.database_url)
    with sf() as s:
        email_service.add_style_sample(
            s, StyleSampleIn(owner="alim@firmam.example", message_id="sent-1", to="Ali Veli <ali@atlas.example>",
                             body="Sayın Ali Bey,\n\nTeklifinizi değerlendirip dönüş yapacağız, teşekkür ederiz.\n\nSaygılarımla,\nMehmet",
                             sent_at="2026-11-30T09:00:00+03:00"),
        )  # fmt: skip
    out = agent.process_email(payload)
    assert out["analysis"]["style_applied"] and out["analysis"]["draft_reply"].startswith("Sayın Ali Bey,")
    assert agent.process_email(payload)["duplicate"] is True
    with sf() as s:
        assert s.scalars(select(EmailLog)).one().style_applied is True
        assert email_service.stats(s)["toplam"] >= 1
        assert email_service.build_digest(s, __import__("datetime").date(2026, 12, 1))


def test_mailbox_state_and_outbox_timestamps_on_postgres(stack):
    _, settings, _, _ = stack
    _, sf = make_session_factory(settings.database_url)
    cfg = mailbox.MailboxConfig(host="h", user="u@x.example", password="p")
    with sf() as s:
        st = mailbox._state(s, cfg)
        st.last_uid, st.fetched_total = 7, 3
        s.commit()
        assert s.scalars(select(MailboxState)).one().last_uid == 7
        outbox.enqueue_notice(s, "hata", "deneme", dedupe="x")
        s.commit()


def test_old_schema_gets_new_columns_on_postgres():
    url = fresh_db("t_old")
    eng = create_engine(normalize_url(url))
    with eng.begin() as c:
        c.execute(text("CREATE TABLE email_log (id SERIAL PRIMARY KEY, message_id TEXT)"))
        c.execute(text("CREATE TABLE documents (id SERIAL PRIMARY KEY)"))
    email_factory(url)  # eksik sütunlar ve tablolar eklenir, boolean varsayılanı Postgres'te geçerli olmalı
    assert "style_applied" in {c["name"] for c in inspect(eng).get_columns("email_log")}
    make_session_factory(url)
    assert {"company_id", "learn_key"} <= {c["name"] for c in inspect(eng).get_columns("documents")}


def test_concurrent_startup_does_not_crash(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    url = fresh_db("t_race")
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: make_session_factory(url), range(4)))
