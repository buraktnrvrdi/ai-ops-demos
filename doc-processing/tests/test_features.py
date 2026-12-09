"""Gerçek kullanım özellikleri: toplu/ZIP yükleme, klasör izleme, firma eşleştirme, aktarım ve bildirim,
öğrenen düzeltmeler."""

import io
import json
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from docproc import companies, folderwatch, learning, outbox, policy, service
from docproc.app import create_app
from docproc.db import (
    AUTO_APPROVED,
    PENDING,
    AuditLog,
    Company,
    Document,
    LearnedRule,
    OutboxJob,
    make_session_factory,
)  # fmt: skip
from docproc.schemas import Extraction, NumField, StrField
from docproc.settings import Settings
from shared.llm import get_llm

DOCS = Path(__file__).resolve().parents[2] / "sample-data" / "documents"
INVOICE = DOCS / "doc_06_commercial_invoice.pdf"
CLEAN = next(p for p in sorted(DOCS.glob("*.pdf")) if p.name != INVOICE.name)
TOKEN = "gizli-token"


class NoMail:
    def health(self):
        raise RuntimeError

    def stats(self):
        raise RuntimeError

    def emails(self, **_):
        return []


@pytest.fixture(autouse=True)
def reset_globals():
    yield
    policy.configure(Settings("sqlite://", Path("."), "x"))
    outbox.configure(Settings("sqlite://", Path("."), "x"))
    outbox.CONFIG.events = {"inceleme", "hata", "vade", "acil"}


def make(tmp_path, **kw):
    s = Settings(f"sqlite:///{tmp_path / 'a.db'}", tmp_path / "up", TOKEN, **kw)
    app = create_app(s, llm=get_llm("mock"), email_client=NoMail())
    c = TestClient(app, follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    return c, s


def session_for(settings):
    return make_session_factory(settings.database_url)[1]()


def zip_of(*items: tuple[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in items:
            zf.writestr(name, data)
    return buf.getvalue()


# ---------------------------------------------------------------- toplu yükleme / ZIP
def test_zip_extracts_only_real_pdfs():
    pdf = INVOICE.read_bytes()
    files, skipped = folderwatch.pdfs_from_zip(
        zip_of(
            ("a/fatura.pdf", pdf),
            ("notlar.txt", b"x"),
            ("sahte.pdf", b"bu pdf degil"),
            ("__MACOSX/._a.pdf", pdf),
        )
    )
    assert [n for n, _ in files] == ["fatura.pdf"]  # yol çıkışı yok: yalnızca dosya adı
    assert any("notlar.txt" in m for m in skipped) and any("sahte.pdf" in m for m in skipped)


def test_zip_rejects_corrupt_archive():
    with pytest.raises(folderwatch.ZipError):
        folderwatch.pdfs_from_zip(b"PK\x03\x04bozuk")


def test_api_batch_upload_accepts_pdfs_and_zip(tmp_path):
    c, s = make(tmp_path)
    pdf, other = INVOICE.read_bytes(), CLEAN.read_bytes()
    r = c.post(
        "/documents/batch",
        files=[
            ("file", ("tek.pdf", pdf, "application/pdf")),
            ("file", ("paket.zip", zip_of(("b.pdf", other), ("c.txt", b"x")), "application/zip")),
        ],
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert r.status_code == 201
    body = r.json()
    assert len(body["documents"]) == 2 and any("c.txt" in m for m in body["skipped"])


def test_ui_upload_takes_zip(tmp_path):
    c, s = make(tmp_path)
    r = c.post(
        "/ui/upload",
        files=[
            (
                "file",
                (
                    "p.zip",
                    zip_of(("1.pdf", INVOICE.read_bytes()), ("2.pdf", CLEAN.read_bytes())),
                    "application/zip",
                ),
            )
        ],
    )
    assert r.status_code == 303 and "2+belge" in r.headers["location"]


# ---------------------------------------------------------------- klasör izleme
def test_folder_watch_processes_moves_and_skips_unsettled(tmp_path):
    watch = tmp_path / "gelen"
    watch.mkdir()
    (watch / "fatura.pdf").write_bytes(INVOICE.read_bytes())
    (watch / "paket.zip").write_bytes(zip_of(("x.pdf", CLEAN.read_bytes())))
    (watch / "bozuk.pdf").write_bytes(b"pdf degil")
    (watch / "readme.txt").write_text("yok sayilir")
    (watch / "yeni.pdf").write_bytes(INVOICE.read_bytes())
    c, s = make(tmp_path)
    old = time.time() - 60
    for name in ("fatura.pdf", "paket.zip", "bozuk.pdf"):
        import os

        os.utime(watch / name, (old, old))
    with session_for(s) as session:
        res = folderwatch.scan(watch, session, s.upload_dir, get_llm("mock"))
        assert res.processed == 2 and res.failed == 1
        docs = list(session.scalars(select(Document).order_by(Document.id)))
        assert [d.source_ref for d in docs] == ["klasor:fatura.pdf", "klasor:paket.zip"]
        assert all(
            a.actor == "klasor-izleme"
            for a in session.scalars(select(AuditLog).where(AuditLog.action == "ingested"))
        )
    assert len(list((watch / "islendi").iterdir())) == 2
    assert len(list((watch / "hata").iterdir())) == 1
    assert (watch / "yeni.pdf").exists() and (watch / "readme.txt").exists()  # yazılıyor olabilir / PDF değil


def test_folder_watch_stops_when_budget_is_full(tmp_path):
    watch = tmp_path / "gelen"
    watch.mkdir()
    f = watch / "a.pdf"
    f.write_bytes(INVOICE.read_bytes())
    import os

    os.utime(f, (time.time() - 60, time.time() - 60))
    c, s = make(tmp_path)
    with session_for(s) as session:
        res = folderwatch.scan(
            watch, session, s.upload_dir, get_llm("mock"), budget_check=lambda: "bütçe doldu"
        )
    assert res.processed == 0 and f.exists() and res.messages == ["bütçe doldu"]


# ---------------------------------------------------------------- firma eşleştirme
@pytest.mark.parametrize(
    "a, b",
    [
        ("Ege Zeytin Ürünleri San. Ltd. Şti.", "EGE ZEYTİN"),
        ("Rhein Feinkost GmbH", "rhein feinkost"),
        ("Pasta Bella S.r.l.", "Pasta Bella SRL"),
    ],
)
def test_core_key_ignores_legal_suffixes_case_and_accents(a, b):
    assert companies.core_key(a) == companies.core_key(b)


def test_core_key_keeps_different_companies_apart():
    assert companies.core_key("Ege Zeytin Ltd.") != companies.core_key("Ege Zeytinyağı Ltd.")


def test_match_by_tax_id_then_name_and_tax_conflict(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        companies.create(session, "Ege Zeytin Ürünleri San. Ltd. Şti.", "9990112233")
        session.commit()
        assert companies.match(session, "tamamen farklı ad", "999-011-2233").method == "vergi_no"
        assert companies.match(session, "EGE ZEYTİN", None).method == "ad"
        assert companies.match(session, "Başka Firma", "1111111111") is None
        m = companies.match(session, "Ege Zeytin", "5550001111")
        ex = _extraction(seller_name="Ege Zeytin", seller_tax_id="5550001111")
        assert [i.code for i in companies.issues_for(m, ex, False)] == ["tax_id_mismatch"]
        assert [i.code for i in companies.issues_for(None, ex, True)] == ["unknown_supplier"]
        assert companies.issues_for(None, ex, False) == []


def _extraction(**values) -> Extraction:
    data = {}
    for name, field in Extraction.model_fields.items():
        if name == "items":
            continue
        cls = NumField if "NumField" in str(field.annotation) else StrField
        v = values.get(name)
        data[name] = cls(value=v, confidence=0.95 if v is not None else 0.0)
    return Extraction(**data, items=[])


def test_approval_registers_seller_and_links_later_documents(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        doc = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        assert doc.status == PENDING and doc.company_id is None
        service.approve(session, doc, "ayse")
        company = session.scalars(select(Company)).one()
        assert company.origin == "onaydan" and doc.company_id == company.id
        # aynı satıcıdan yazımı farklı ikinci belge aynı firmaya bağlanır
        assert companies.match(session, company.name.upper(), None).company.id == company.id


def test_company_pages_add_import_merge_and_relink(tmp_path):
    c, s = make(tmp_path)
    assert c.get("/firmalar").status_code == 200
    r = c.post(
        "/firmalar", data={"name": "Ege Zeytin Ltd.", "tax_id": "9990112233", "aliases": "EGE\nEge Z."}
    )
    assert r.status_code == 303 and "Firma+eklendi" in r.headers["location"]
    assert (
        "Bu+vergi+no+zaten"
        in c.post("/firmalar", data={"name": "X Firma", "tax_id": "9990112233"}).headers["location"]
    )
    csv = b"ad;vergi_no\nPasta Bella S.r.l.;8880001111\nRhein Feinkost GmbH;\n"
    r = c.post("/firmalar/ice-aktar", files={"file": ("f.csv", csv, "text/csv")})
    assert "2+firma+eklendi" in r.headers["location"]
    with session_for(s) as session:
        ids = {x.name: x.id for x in session.scalars(select(Company))}
    r = c.post(
        "/firmalar/birlestir", data={"keep": ids["Ege Zeytin Ltd."], "drop": ids["Rhein Feinkost GmbH"]}
    )
    assert "birle%C5%9Ftirildi" in r.headers["location"]
    page = c.get("/firmalar").text
    assert "Rhein Feinkost GmbH" in page  # diğer yazım olarak kalır
    assert c.post(f"/firmalar/{ids['Pasta Bella S.r.l.']}/sil").status_code == 303


def test_strict_mode_flags_unknown_supplier(tmp_path):
    c, s = make(tmp_path, require_known_supplier=True)
    with session_for(s) as session:
        doc = service.ingest_pdf(session, s.upload_dir, CLEAN.read_bytes(), "a.pdf", get_llm("mock"))
        assert doc.status == PENDING
        issues = json.loads(doc.validated_json)["issues"]
        assert any(i["code"] == "unknown_supplier" for i in issues)


def test_viewer_cannot_change_companies(tmp_path):
    s = Settings(
        f"sqlite:///{tmp_path / 'u.db'}",
        tmp_path / "up",
        TOKEN,
        auth_mode="users",
        admin_password="Sifre-12345",
    )
    app = create_app(s, llm=get_llm("mock"), email_client=NoMail())
    c = TestClient(app, follow_redirects=False)
    from docproc import accounts

    with session_for(s) as session:
        accounts.create_user(session, "izleyici", "Izleyici-12345", "viewer")
    c.post("/login", data={"username": "izleyici", "password": "Izleyici-12345"})
    assert c.get("/firmalar").status_code == 200
    assert c.post("/firmalar", data={"name": "Yeni"}).status_code == 403
    assert c.get("/entegrasyonlar").status_code == 403


# ---------------------------------------------------------------- aktarım ve bildirim
class Recorder:
    """outbox._post yerine geçer: gönderilenleri toplar, istenirse hata verir."""

    def __init__(self):
        self.calls = []
        self.fail = False

    def __call__(self, url, body, headers=None):
        if self.fail:
            raise outbox.DeliveryError("kapalı")
        self.calls.append(
            (url, json.loads(body if isinstance(body, bytes) else json.dumps(body)), headers or {})
        )


@pytest.fixture
def rec(monkeypatch):
    r = Recorder()
    monkeypatch.setattr(outbox, "_post", r)
    return r


def test_nothing_is_queued_when_no_channel_is_configured(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        assert session.scalars(select(OutboxJob)).first() is None


def test_approved_document_is_exported_signed_and_only_once(tmp_path, rec):
    c, s = make(tmp_path, export_webhook_url="https://muhasebe.example/hook", export_webhook_secret="s3")
    with session_for(s) as session:
        doc = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        assert session.scalars(select(OutboxJob)).first() is None  # inceleme bekliyor: henüz aktarılmaz
        service.approve(session, doc, "ayse")
        assert outbox.enqueue_export(session, doc) is False  # tekrar kuyruğa girmez (dedupe)
        session.commit()
        assert outbox.process_due(session) == {"sent": 1, "failed": 0, "retry": 0}
    url, body, headers = rec.calls[0]
    assert url == "https://muhasebe.example/hook"
    assert body["event"] == "document.approved" and body["document"]["approved_by"] == "human"
    assert body["fields"]["document_number"] and body["items"] and body["items"][0]["position"] == 1


def test_signature_matches_hmac():
    assert outbox.sign("s3", b"{}") == "sha256=" + __import__("hmac").new(b"s3", b"{}", "sha256").hexdigest()


def test_auto_approved_documents_are_exported_on_ingest(tmp_path, rec):
    c, s = make(tmp_path, export_webhook_url="https://x.example/h")
    with session_for(s) as session:
        for p in DOCS.glob("*.pdf"):
            doc = service.ingest_pdf(session, s.upload_dir, p.read_bytes(), p.name, get_llm("mock"))
            if doc.status == AUTO_APPROVED:
                break
        else:
            pytest.skip("örnek külliyatta otomatik onaylanan belge yok")
        job = session.scalars(select(OutboxJob)).first()
        assert job and job.kind == "export" and job.document_id == doc.id


def test_failed_delivery_is_retried_with_backoff_then_gives_up(tmp_path, rec):
    c, s = make(tmp_path, export_webhook_url="https://x.example/h")
    rec.fail = True
    with session_for(s) as session:
        doc = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        service.approve(session, doc, "a")
        now = outbox.datetime.now(outbox.UTC)
        assert outbox.process_due(session, now)["retry"] == 1
        job = session.scalars(select(OutboxJob)).one()
        assert job.attempts == 1 and job.status == "pending" and job.last_error
        assert outbox.process_due(session, now)["retry"] == 0  # bekleme süresi dolmadan denenmez
        for _ in range(outbox.MAX_ATTEMPTS):
            now = now + outbox.timedelta(days=1)
            outbox.process_due(session, now)
        assert session.scalars(select(OutboxJob)).one().status == "failed"
        rec.fail = False
        assert outbox.retry(session, job.id) is True
        assert outbox.process_due(session)["sent"] == 1


def test_notifications_for_review_and_failure_respect_event_filter(tmp_path, rec):
    c, s = make(
        tmp_path,
        slack_webhook_url="https://hooks.slack.example/x",
        notify_events="inceleme",
        public_base_url="https://panel.example",
    )
    with session_for(s) as session:
        doc = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        bad = service.ingest_pdf(session, s.upload_dir, b"%PDF-1.4 bozuk", "b.pdf", get_llm("mock"))
        assert bad.status == "failed"
        outbox.process_due(session)
    assert len(rec.calls) == 1  # "hata" olayı süzgeçte yok
    text = rec.calls[0][1]["text"]
    assert "İnceleme bekliyor" in text and f"https://panel.example/ui/documents/{doc.id}" in text


def test_due_digest_is_sent_once_per_day(tmp_path, rec):
    from datetime import UTC, datetime

    from docproc import worker

    c, s = make(
        tmp_path,
        telegram_bot_token="123:abc",
        telegram_chat_id="42",
        notify_events="vade",
        notify_daily_at="08:30",
    )
    with session_for(s) as session:
        service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        morning = datetime(2026, 11, 20, 7, 0, tzinfo=UTC)  # 10:00 İstanbul
        assert worker.tick_due_digest(session, morning) is True
        assert worker.tick_due_digest(session, morning) is False  # aynı gün ikinci kez gitmez
        early = datetime(2026, 11, 21, 4, 0, tzinfo=UTC)  # 07:00 İstanbul: saat gelmedi
        assert worker.tick_due_digest(session, early) is False
        outbox.process_due(session)
    assert rec.calls[0][0].startswith("https://api.telegram.org/bot123:abc/")
    assert "Ödeme vadeleri" in rec.calls[0][1]["text"]


def test_urgent_emails_are_notified_once(tmp_path, rec):
    from docproc import worker

    class Mail(NoMail):
        def emails(self, **_):
            return [{"id": 7, "konu": "BU NE REZALET", "gonderen": "Burcu", "ozet": "3 haftadır gelmedi"}]

    c, s = make(tmp_path, notify_webhook_url="https://n.example/h", notify_events="acil")
    with session_for(s) as session:
        assert worker.tick_urgent_emails(session, Mail()) == 1
        assert worker.tick_urgent_emails(session, Mail()) == 0
        outbox.process_due(session)
    assert rec.calls[0][1]["event"] == "acil"


def test_export_json_endpoint_pages_by_id(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        d1 = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        service.approve(session, d1, "a")
    h = {"Authorization": f"Bearer {TOKEN}"}
    body = c.get("/export.json", headers=h).json()
    assert body["count"] == 1 and body["documents"][0]["document"]["id"] == d1.id
    assert c.get(f"/export.json?after_id={body['next_after_id']}", headers=h).json()["count"] == 0
    assert TestClient(c.app).get("/export.json").status_code == 401  # kimliksiz istemci


def test_integrations_page_never_shows_secrets(tmp_path):
    c, s = make(
        tmp_path,
        telegram_bot_token="123456:SECRET-TOKEN",
        telegram_chat_id="42",
        export_webhook_url="https://x.example/h",
        export_webhook_secret="HMAC-SECRET",
    )
    page = c.get("/entegrasyonlar").text
    assert "Telegram" in page and "SECRET" not in page


def test_worker_starts_only_when_a_feature_is_configured(tmp_path):
    from docproc.worker import Worker

    c, s = make(tmp_path)
    assert Worker(s, make_session_factory(s.database_url)[1], get_llm("mock")).needed is False
    outbox.configure(Settings("sqlite://", tmp_path, "x", slack_webhook_url="https://h.example/x"))
    assert Worker(s, make_session_factory(s.database_url)[1], get_llm("mock")).needed is True


# ---------------------------------------------------------------- öğrenen düzeltmeler
def test_value_rule_needs_repeated_human_corrections_then_applies(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        key = "ad:ege zeytin"
        ex = _extraction(seller_name="Ege Zeytin", currency="TL")
        assert learning.apply(session, key, ex, 2) == []
        learning.record(session, key, "currency", "TL", "TRY")
        session.commit()
        assert learning.apply(session, key, ex, 2) == []  # bir kez yetmez
        learning.record(session, key, "currency", "TL", "TRY")
        session.commit()
        assert learning.apply(session, key, ex, 2) == [("currency", "TL", "TRY")]
        assert ex.currency.value == "TRY"
        assert (
            learning.apply(session, "ad:baska firma", _extraction(currency="TL"), 2) == []
        )  # başka satıcıya sızmaz


def test_unlearnable_fields_are_ignored(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        for f in ("document_number", "total_amount", "items[0].quantity", "issue_date"):
            assert learning.record(session, "ad:x", f, "1", "2") is None


def test_reverting_a_learned_value_turns_the_rule_off(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        for _ in range(2):
            learning.record(session, "ad:x", "currency", "TL", "TRY")
        rule = learning.record(session, "ad:x", "currency", "TRY", "TL")  # insan geri aldı
        assert rule.active is False
        assert learning.apply(session, "ad:x", _extraction(currency="TL"), 1) == []


def test_day_month_swap_rule(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        for _ in range(2):
            assert learning.record(session, "ad:x", "issue_date", "2026-05-11", "2026-11-05")
        ex = _extraction(issue_date="2026-03-07")
        assert learning.apply(session, "ad:x", ex, 2) == [("issue_date", "2026-03-07", "2026-07-03")]
        ex2 = _extraction(issue_date="2026-03-27")  # gün > 12: belirsiz değil, dokunulmaz
        assert learning.apply(session, "ad:x", ex2, 2) == []
        assert (
            learning.record(session, "ad:x", "issue_date", "2026-05-11", "2026-01-01") is None
        )  # swap değil


def test_end_to_end_human_fix_is_learned_and_audited(tmp_path):
    c, s = make(tmp_path, learn_min_count=1)
    with session_for(s) as session:
        d1 = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        assert d1.learn_key
        old = json.loads(d1.raw_json)["incoterms"]["value"]
        service.update_fields(session, d1, {"incoterms": "DAP"}, "ayse")
        service.approve(session, d1, "ayse")
        rule = session.scalars(select(LearnedRule)).one()
        assert (rule.field, rule.wrong, rule.right, rule.seen) == ("incoterms", old, "DAP", 1)
        d2 = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "b.pdf", get_llm("mock"))
        assert json.loads(d2.raw_json)["incoterms"]["value"] == "DAP"
        entry = session.scalars(
            select(AuditLog).where(AuditLog.document_id == d2.id, AuditLog.action == "learned_correction")
        ).one()
        assert (entry.actor, entry.field, entry.old_value, entry.new_value) == (
            "ogrenilen-kural",
            "incoterms",
            old,
            "DAP",
        )
        assert session.get(LearnedRule, rule.id).applied == 1


def test_learning_can_be_disabled(tmp_path):
    c, s = make(tmp_path, learning_enabled=False)
    with session_for(s) as session:
        d1 = service.ingest_pdf(session, s.upload_dir, INVOICE.read_bytes(), "a.pdf", get_llm("mock"))
        service.update_fields(session, d1, {"incoterms": "DAP"}, "ayse")
        assert session.scalars(select(LearnedRule)).first() is None


def test_learned_rules_page_toggle_and_delete(tmp_path):
    c, s = make(tmp_path)
    with session_for(s) as session:
        r = learning.record(session, "ad:ege", "currency", "TL", "TRY")
        session.commit()
        rid = r.id
    assert "TRY" in c.get("/ogrenilen").text
    assert c.post(f"/ogrenilen/{rid}/degistir").status_code == 303
    with session_for(s) as session:
        assert session.get(LearnedRule, rid).active is False
    c.post(f"/ogrenilen/{rid}/sil")
    with session_for(s) as session:
        assert session.get(LearnedRule, rid) is None


# ---------------------------------------------------------------- eski veritabanı
def test_old_database_without_new_columns_is_upgraded(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE documents (id INTEGER PRIMARY KEY, filename VARCHAR, stored_name VARCHAR, status VARCHAR)"
    )
    db.execute("INSERT INTO documents (filename, stored_name, status) VALUES ('a.pdf', 'x', 'approved')")
    db.commit()
    db.close()
    _, sf = make_session_factory(f"sqlite:///{path}")
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(documents)")}
    assert {"company_id", "learn_key"} <= cols
    make_session_factory(f"sqlite:///{path}")  # ikinci açılış hata vermez
