"""Genel arama: firma, belge, belge kalemi ve e-posta."""

import pytest
from fastapi.testclient import TestClient
from tests.test_real_use import DOCS, AgentApi

from docproc.app import create_app
from docproc.db import Document, LineItemRow, make_session_factory
from docproc.localagent import InProcessEmailAgent
from docproc.settings import Settings
from emailagent.settings import EmailSettings
from shared.llm import get_llm

TOKEN = "gizli-token"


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
    for p in sorted(DOCS.glob("*.pdf"))[:8]:
        c.post("/ui/upload", files=[("file", (p.name, p.read_bytes(), "application/pdf"))])
    c.post(
        "/eposta/ice-aktar",
        data={"konu": "Zeytinyağı fiyat teklifi", "gonderen": "Ayşe <a@ege.com>", "metin": "Merhaba"},
    )
    return c, settings


def first_seller(settings):
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        return next(d.seller_name for d in s.query(Document) if d.seller_name)


def test_search_finds_company_documents_and_summary(env):
    c, settings = env
    name = first_seller(settings)
    html = c.get("/ara", params={"q": name[:6].lower()}).text
    assert "Firmalar" in html and name in html and "Belgeler (" in html


def test_search_finds_line_item_descriptions(env):
    c, settings = env
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        desc = s.query(LineItemRow).filter(LineItemRow.description.isnot(None)).first().description
    html = c.get("/ara", params={"q": desc[:8]}).text
    assert "Belge kalemlerinde" in html


def test_search_finds_emails_by_subject_and_sender(env):
    c, _ = env
    assert "Zeytinyağı fiyat teklifi" in c.get("/ara", params={"q": "zeytinyağı"}).text
    assert "Zeytinyağı fiyat teklifi" in c.get("/ara", params={"q": "ayşe"}).text


def test_search_finds_emails_by_sender_address(env):
    c, _ = env
    html = c.get("/ara", params={"q": "a@ege.com"}).text
    assert "Zeytinyağı fiyat teklifi" in html and "a@ege.com" in html
    assert "Zeytinyağı fiyat teklifi" in c.get("/ara", params={"q": "@ege"}).text
    assert "Zeytinyağı fiyat teklifi" in c.get("/eposta", params={"ara": "A@EGE.com"}).text
    assert "sonuç bulunamadı" in c.get("/ara", params={"q": "baska@yok.com"}).text


def test_search_edge_cases(env):
    c, _ = env
    assert "En az 2 karakter" in c.get("/ara", params={"q": "a"}).text
    assert "sonuç bulunamadı" in c.get("/ara", params={"q": "yok-boyle-bir-sey-xyz"}).text
    assert "sonuç bulunamadı" in c.get("/ara", params={"q": "%%"}).text  # joker olarak yorumlanmaz
    assert c.get("/ara").status_code == 200


def test_search_escapes_query_and_requires_login(env, tmp_path):
    c, _ = env
    html = c.get("/ara", params={"q": "<script>alert(1)</script>"}).text
    assert "<script>alert(1)</script>" not in html
    anon = TestClient(
        create_app(Settings(f"sqlite:///{tmp_path / 'z.db'}", tmp_path / "u", TOKEN), llm=get_llm("mock")),
        follow_redirects=False,
    )
    assert anon.get("/ara", params={"q": "abc"}).status_code in (303, 401)


def test_search_box_is_in_the_menu(env):
    c, _ = env
    assert 'action="/ara"' in c.get("/").text
