"""Gerçek kullanım: çoklu yükleme, arama/filtre, .eml ve yapıştırma ile e-posta içe aktarma."""

from email.message import EmailMessage
from pathlib import Path
from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient

from docproc import mailimport
from docproc.app import create_app
from docproc.db import Document, make_session_factory
from docproc.localagent import InProcessEmailAgent
from docproc.settings import Settings
from emailagent.settings import EmailSettings
from shared.llm import get_llm

DOCS = Path(__file__).resolve().parents[2] / "sample-data" / "documents"
INVOICE = DOCS / "doc_06_commercial_invoice.pdf"
TOKEN = "gizli-token"


class AgentApi:
    """Panelin okuduğu e-posta uçlarını süreç içi ajandan karşılar."""

    def __init__(self, agent):
        self.a = agent

    def process_email(self, payload):
        return self.a.process_email(payload)

    def link_attachment(self, email_id, payload):
        return self.a.link_attachment(email_id, payload)

    def emails(self, **filters):
        from emailagent import service

        with self.a._sessions() as s:
            return [service.email_row(e) for e in service.recent_emails(s, limit=200)]

    def stats(self):
        return {"toplam": 0, "acil": 0, "insan_gereken": 0, "taslak_bekleyen": 0}


@pytest.fixture
def env(tmp_path):
    settings = Settings(f"sqlite:///{tmp_path / 'app.db'}", tmp_path / "uploads", TOKEN)
    agent = InProcessEmailAgent(
        EmailSettings(TOKEN, f"sqlite:///{tmp_path / 'e.db'}", tmp_path / "taslaklar"), get_llm("mock")
    )
    c = TestClient(
        create_app(settings, llm=get_llm("mock"), email_client=AgentApi(agent)), follow_redirects=False
    )
    c.post("/login", data={"token": TOKEN})
    return c, settings


def note(r):
    return unquote_plus(r.headers["location"])


def test_multi_upload_processes_every_file_and_reports_counts(env):
    c, settings = env
    names = sorted(DOCS.glob("*.pdf"))[:3]
    files = [("file", (p.name, p.read_bytes(), "application/pdf")) for p in names]
    r = c.post("/ui/upload", files=files)
    assert r.status_code == 303 and "3 belge işlendi" in note(r)
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        assert s.query(Document).count() == 3


def test_multi_upload_skips_bad_file_but_keeps_good_ones(env):
    c, _ = env
    files = [
        ("file", ("iyi.pdf", INVOICE.read_bytes(), "application/pdf")),
        ("file", ("kotu.pdf", b"bu pdf degil", "application/pdf")),
    ]
    r = c.post("/ui/upload", files=files)
    assert "1 belge işlendi" in note(r) and "kotu.pdf" in note(r)


def test_single_upload_still_opens_the_document(env):
    c, _ = env
    r = c.post("/ui/upload", files=[("file", ("a.pdf", INVOICE.read_bytes(), "application/pdf"))])
    assert r.headers["location"].startswith("/ui/documents/")


def test_document_search_and_type_filter(env):
    c, _ = env
    for p in sorted(DOCS.glob("*.pdf"))[:6]:
        c.post("/ui/upload", files=[("file", (p.name, p.read_bytes(), "application/pdf"))])
    allhtml = c.get("/belgeler").text
    first = sorted(DOCS.glob("*.pdf"))[0].name
    assert first in allhtml
    one = c.get("/belgeler", params={"q": first}).text
    assert first in one and sorted(DOCS.glob("*.pdf"))[1].name not in one
    assert "eşleşen belge yok" in c.get("/belgeler", params={"q": "yok-boyle-bir-sey"}).text
    assert "Temizle" in c.get("/belgeler", params={"tur": "packing_list"}).text
    # % ve _ joker olarak yorumlanmaz
    assert "eşleşen belge yok" in c.get("/belgeler", params={"q": "%"}).text


def eml(subject="Teklif talebi", with_pdf=True, html=None):
    m = EmailMessage()
    m["From"] = "Ayşe Demir <ayse@tedarikci.com>"
    m["To"] = "satinalma@firma.com"
    m["Subject"] = subject
    m["Date"] = "Tue, 01 Dec 2026 10:00:00 +0300"
    m["Message-ID"] = f"<{subject}@tedarikci.com>"
    m.set_content("Merhaba, 500 adet için fiyat teklifi rica ederim.")
    if html:
        m.add_alternative(html, subtype="html")
    if with_pdf:
        m.add_attachment(INVOICE.read_bytes(), maintype="application", subtype="pdf", filename="fatura.pdf")
    m.add_attachment(b"x", maintype="application", subtype="zip", filename="ek.zip")
    return m.as_bytes()


def test_parse_eml_extracts_fields_and_splits_attachments():
    p = mailimport.parse_eml(eml(html="<p>Merhaba <b>HTML</b></p>"))
    assert p.subject == "Teklif talebi" and "ayse@tedarikci.com" in p.sender
    assert p.html and "HTML" in p.html and p.received_at.startswith("2026-12-01T10:00")
    assert [n for n, _ in p.pdfs] == ["fatura.pdf"] and p.other_attachments == ["ek.zip"]
    assert p.payload()["attachments"] == ["fatura.pdf"]


def test_parse_eml_rejects_garbage_and_oversize():
    with pytest.raises(ValueError):
        mailimport.parse_eml(b"")
    with pytest.raises(ValueError):
        mailimport.parse_eml(b"x" * (mailimport.MAX_EML_BYTES + 1))


def test_eml_import_creates_email_and_processes_pdf_attachment(env):
    c, settings = env
    r = c.post("/eposta/ice-aktar", files=[("eml", ("a.eml", eml(), "message/rfc822"))])
    assert r.status_code == 303 and r.headers["location"].startswith("/eposta/")
    assert "1 e-posta içe aktarıldı" in note(r) and "1 PDF eki" in note(r) and "ek.zip" in note(r)
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        docs = s.query(Document).all()
    assert len(docs) == 1 and docs[0].source_ref.startswith("email:")
    again = c.post("/eposta/ice-aktar", files=[("eml", ("a.eml", eml(), "message/rfc822"))])
    assert "zaten kayıtlıydı" in note(again)
    with sf() as s:
        assert s.query(Document).count() == 1  # tekrar içe aktarma belge çoğaltmaz


def test_paste_import_and_validation(env):
    c, _ = env
    r = c.post("/eposta/ice-aktar", data={"konu": "Fiyat", "gonderen": "x@y.com", "metin": "Merhaba, fiyat?"})
    assert r.status_code == 303 and r.headers["location"].startswith("/eposta/")
    empty = c.post("/eposta/ice-aktar", data={"konu": "boş", "metin": "  "})
    assert empty.headers["location"].startswith("/eposta/ice-aktar") and "boş" in note(empty)
    assert "Fiyat" in c.get("/eposta").text


def test_bad_eml_is_reported_not_crashing(env):
    c, _ = env
    r = c.post("/eposta/ice-aktar", files=[("eml", ("kotu.eml", b"", "message/rfc822"))])
    assert r.headers["location"].startswith("/eposta/ice-aktar") and "kotu.eml" in note(r)


def test_email_search_filters_by_subject_or_sender(env):
    c, _ = env
    c.post("/eposta/ice-aktar", data={"konu": "Cıvata teklifi", "gonderen": "a@a.com", "metin": "Fiyat?"})
    c.post("/eposta/ice-aktar", data={"konu": "Rulman siparişi", "gonderen": "b@b.com", "metin": "Sipariş"})
    html = c.get("/eposta", params={"ara": "cıvata"}).text.lower()
    assert "cıvata teklifi" in html and "rulman" not in html


def test_import_page_requires_write_role_and_login(env, tmp_path):
    c, _ = env
    assert c.get("/eposta/ice-aktar").status_code == 200
    anon = TestClient(
        create_app(Settings(f"sqlite:///{tmp_path / 'z.db'}", tmp_path / "u", TOKEN), llm=get_llm("mock")),
        follow_redirects=False,
    )
    assert anon.get("/eposta/ice-aktar").status_code in (303, 401)
