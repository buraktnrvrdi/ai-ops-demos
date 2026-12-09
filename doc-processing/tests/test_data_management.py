"""Veri yönetimi: kalıcı silme, saklama süresi ve yedek."""

import sqlite3
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from docproc import backup, retention, service
from docproc.app import create_app
from docproc.db import AuditLog, Document, LineItemRow, make_session_factory
from docproc.localagent import InProcessEmailAgent
from docproc.settings import Settings
from emailagent import service as email_service
from emailagent.app import create_app as create_email_app
from emailagent.db import EmailLog
from emailagent.settings import EmailSettings
from shared.llm import get_llm

SAMPLE = (
    Path(__file__).resolve().parents[2] / "sample-data" / "documents" / "doc_06_commercial_invoice.pdf"
)  # incelemeye düşer
TOKEN = "gizli-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def settings(tmp_path):
    return Settings(f"sqlite:///{tmp_path / 'app.db'}", tmp_path / "uploads", TOKEN)


@pytest.fixture
def client(settings):
    c = TestClient(create_app(settings, llm=get_llm("mock")), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    return c


def upload(client):
    r = client.post(
        "/documents", headers=AUTH, files={"file": ("fatura.pdf", SAMPLE.read_bytes(), "application/pdf")}
    )
    assert r.status_code == 201
    return r.json()["id"]


# ---- belge silme ---------------------------------------------------------------------------


def test_delete_removes_row_items_file_and_scrubs_audit_values(client, settings):
    doc_id = upload(client)
    client.patch(
        f"/documents/{doc_id}/fields", headers=AUTH, json={"changes": {"seller_name": "Gizli Firma A.Ş."}}
    )
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        stored = s.get(Document, doc_id).stored_name
        assert s.scalar(select(LineItemRow).where(LineItemRow.document_id == doc_id)) is not None
    assert (settings.upload_dir / stored).exists()

    r = client.delete(f"/documents/{doc_id}", headers=AUTH)
    assert r.status_code == 200 and r.json() == {"silindi": doc_id}
    assert not (settings.upload_dir / stored).exists()
    with sf() as s:
        assert s.get(Document, doc_id) is None
        assert s.scalar(select(LineItemRow).where(LineItemRow.document_id == doc_id)) is None
        rows = list(s.scalars(select(AuditLog).where(AuditLog.document_id == doc_id)))
    assert {a.action for a in rows} >= {"ingested", "field_edited", "silindi"}  # kim/ne zaman kalır
    assert all(a.old_value is None and (a.new_value is None or "Gizli" not in a.new_value) for a in rows)
    assert client.get(f"/documents/{doc_id}", headers=AUTH).status_code == 404


def test_delete_through_the_panel_asks_confirmation_and_redirects(client):
    doc_id = upload(client)
    page = client.get(f"/ui/documents/{doc_id}").text
    assert "Belgeyi kalıcı olarak sil" in page and "KALICI olarak silinecek" in page
    r = client.post(f"/ui/documents/{doc_id}/sil")
    assert r.status_code == 303 and r.headers["location"].startswith("/belgeler")
    assert "silindi" in unquote_plus(r.headers["location"])
    assert client.get(f"/ui/documents/{doc_id}").status_code == 404


def test_delete_is_disabled_in_the_public_demo(tmp_path):
    s = Settings(f"sqlite:///{tmp_path / 'd.db'}", tmp_path / "u", TOKEN, demo_mode=True)
    c = TestClient(create_app(s, llm=get_llm("mock")), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    doc_id = upload(c)
    assert c.delete(f"/documents/{doc_id}", headers=AUTH).status_code == 403
    assert "Belgeyi kalıcı olarak sil" not in c.get(f"/ui/documents/{doc_id}").text
    assert "kapalıdır" in unquote_plus(c.post(f"/ui/documents/{doc_id}/sil").headers["location"])
    assert c.get(f"/documents/{doc_id}", headers=AUTH).status_code == 200


def test_delete_never_touches_files_outside_the_upload_folder(settings, tmp_path):
    outside = tmp_path / "dokunma.txt"
    outside.write_text("önemli")
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        doc = Document(filename="x.pdf", stored_name="../dokunma.txt", status="pending_review")
        s.add(doc)
        s.commit()
        service.delete_document(s, settings.upload_dir, doc, "test")
    assert outside.exists() and outside.read_text() == "önemli"


# ---- e-posta silme -------------------------------------------------------------------------


@pytest.fixture
def email_env(tmp_path):
    es = EmailSettings(TOKEN, f"sqlite:///{tmp_path / 'e.db'}", tmp_path / "taslak")
    return es, TestClient(create_email_app(llm=get_llm("mock"), settings=es))


def process(c, n=1, **kw):
    payload = {
        "message_id": f"m{n}@x.example", "subject": "Fiyat teklifi", "sender": "Ali <ali@x.example>",
        "body": "Merhaba, 200 koli makarna için fiyat teklifi rica ederiz.",
        "received_at": datetime.now(UTC).isoformat(), "attachments": ["f.pdf"],
    }  # fmt: skip
    payload.update(kw)
    r = c.post("/emails/process", headers=AUTH, json=payload)
    assert r.status_code == 200
    return r.json()


def test_email_delete_removes_record_draft_links_and_eml_file(email_env):
    es, c = email_env
    res = process(c)
    eml = Path(res["draft_path"])
    c.post(
        f"/emails/{res['email_id']}/attachments", headers=AUTH, json={"filename": "f.pdf", "document_id": 5}
    )
    assert eml.exists()
    r = c.delete(f"/emails/{res['email_id']}", headers=AUTH)
    assert r.status_code == 200 and not eml.exists()
    assert c.get(f"/emails/{res['email_id']}", headers=AUTH).status_code == 404
    assert c.delete(f"/emails/{res['email_id']}", headers=AUTH).status_code == 404
    assert c.delete("/emails/1").status_code == 401


def test_panel_email_delete_calls_the_service(client, monkeypatch):
    from docproc import integrations

    calls = []
    monkeypatch.setattr(integrations.EmailAgentClient, "delete_email", lambda self, i: calls.append(i) or {})
    r = client.post("/eposta/7/sil")
    assert r.status_code == 303 and calls == [7]


# ---- saklama süresi ------------------------------------------------------------------------


def age(settings, doc_id, days):
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        s.get(Document, doc_id).created_at = datetime.now(UTC) - timedelta(days=days)
        s.commit()


def test_retention_dry_run_counts_but_deletes_nothing(client, settings, email_env):
    es, ec = email_env
    old = upload(client)
    upload(client)
    age(settings, old, 100)
    process(ec, 1, received_at=(datetime.now(UTC) - timedelta(days=100)).isoformat())
    process(ec, 2)
    result = retention.run(settings, es, 90, apply=False)
    assert (result["belge"], result["eposta"], result["uygulandi"]) == (1, 1, False)
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        assert s.get(Document, old) is not None


def test_retention_apply_deletes_only_expired_records(client, settings, email_env):
    es, ec = email_env
    old, new = upload(client), upload(client)
    age(settings, old, 100)
    process(ec, 1, received_at=(datetime.now(UTC) - timedelta(days=100)).isoformat())
    keep = process(ec, 2)
    result = retention.run(settings, es, 90, apply=True)
    assert (result["belge"], result["eposta"]) == (1, 1)
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        assert s.get(Document, old) is None and s.get(Document, new) is not None
        actions = {a.action for a in s.scalars(select(AuditLog).where(AuditLog.document_id == old))}
    assert "saklama_suresi_doldu" in actions
    assert ec.get(f"/emails/{keep['email_id']}", headers=AUTH).status_code == 200


def test_retention_does_nothing_without_a_period(settings, email_env, capsys, monkeypatch):
    assert retention.run(settings, email_env[0], 0, apply=True) == {
        "gun": 0, "uygulandi": True, "belge": 0, "eposta": 0, "oturum": 0,
    }  # fmt: skip
    monkeypatch.setattr(retention.Settings, "from_env", classmethod(lambda cls: settings))
    monkeypatch.setattr("sys.argv", ["retention"])
    assert retention.main() == 0 and "tanımlı değil" in capsys.readouterr().out


# ---- yedek ---------------------------------------------------------------------------------


def test_backup_contains_databases_uploads_and_drafts_and_is_private(client, settings, email_env, tmp_path):
    es, ec = email_env
    doc_id = upload(client)
    process(ec)
    target = tmp_path / "yedekler"
    archive = backup.make_backup(settings, es, target)
    assert archive.stat().st_mode & 0o077 == 0  # yalnızca sahibi okur
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        assert {"app.db", "email.db", "uploads", "taslaklar"} <= set(names)
        assert any(n.startswith("uploads/") and n.endswith(".pdf") for n in names)
        tar.extract("app.db", tmp_path / "geri", filter="data")
    with sqlite3.connect(tmp_path / "geri" / "app.db") as db:  # yedekten okunabilir ve belgeyi içerir
        assert db.execute("select count(*) from documents where id=?", (doc_id,)).fetchone()[0] == 1


def test_backup_keeps_only_the_newest_ones(settings, email_env, tmp_path):
    target = tmp_path / "y"
    target.mkdir()
    for i in range(5):
        (target / f"yedek-2020010{i}-000000.tar.gz").write_bytes(b"x")
    backup.make_backup(settings, email_env[0], target, keep=3)
    left = sorted(p.name for p in target.glob("yedek-*.tar.gz"))
    assert len(left) == 3 and left[:2] == ["yedek-20200103-000000.tar.gz", "yedek-20200104-000000.tar.gz"]


def test_backup_skips_non_sqlite_databases(tmp_path):
    s = Settings("postgresql://u:p@h/db", tmp_path / "up", TOKEN)
    es = EmailSettings(TOKEN, "postgresql://u:p@h/db2", tmp_path / "t")
    archive = backup.make_backup(s, es, tmp_path / "y")
    with tarfile.open(archive) as tar:
        assert "app.db" not in tar.getnames()


def test_email_service_purge_helper_is_dry_run_by_default(email_env):
    es, ec = email_env
    process(ec, 1, received_at=(datetime.now(UTC) - timedelta(days=50)).isoformat())
    agent = InProcessEmailAgent(es, get_llm("mock"))
    with agent._sessions() as s:
        assert email_service.purge_older_than(s, 30) == 1
        assert s.scalar(select(EmailLog)) is not None  # saymak silmez
