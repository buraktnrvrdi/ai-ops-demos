"""Doğruluk raporu, geri bildirim ve yapay zekâ veri bildirimi."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docproc import accounts
from docproc.app import create_app
from docproc.db import Document, Feedback, make_session_factory
from docproc.quality import accuracy_report, report_csv
from docproc.settings import Settings
from shared.llm import get_llm

DOCS = Path(__file__).resolve().parents[2] / "sample-data" / "documents"
TOKEN = "gizli-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def env(tmp_path):
    settings = Settings(f"sqlite:///{tmp_path / 'a.db'}", tmp_path / "uploads", TOKEN)
    c = TestClient(create_app(settings, llm=get_llm("mock")), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    return c, settings


def upload_all(c, n):
    ids = []
    for p in sorted(DOCS.glob("*.pdf"))[:n]:
        r = c.post("/documents", headers=AUTH, files={"file": (p.name, p.read_bytes(), "application/pdf")})
        ids.append(r.json()["id"])
    return ids


def test_report_counts_edits_only_on_decided_documents(env):
    c, settings = env
    upload_all(c, 6)
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        pending = [d for d in s.query(Document).all() if d.status == "pending_review"]
    assert pending, "örnekte inceleme bekleyen belge olmalı"
    target = pending[0].id
    c.patch(
        f"/documents/{target}/fields", headers=AUTH, json={"changes": {"seller_name": "Düzeltilmiş A.Ş."}}
    )
    with sf() as s:
        before = accuracy_report(s)
    assert before["duzeltilen_belge"] == 0  # henüz karara bağlanmadı → sayılmaz
    assert c.post(f"/documents/{target}/approve", headers=AUTH).status_code == 200
    with sf() as s:
        after = accuracy_report(s)
        assert after["duzeltilen_belge"] == 1 and after["alanlar"][0]["alan"] == "seller_name"
        assert after["karara_baglanan"] >= 1 and not after["yeterli_veri"]
        assert "Satıcı" in report_csv(after).decode("utf-8-sig")


def test_accuracy_page_warns_about_small_sample_and_csv_downloads(env):
    c, _ = env
    html = c.get("/dogruluk").text
    assert "Doğruluk raporu" in html and "Yüzdeler en az 30 belgeden sonra" in html
    r = c.get("/dogruluk.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert c.get("/dogruluk", follow_redirects=False).status_code == 200


def test_accuracy_requires_login(tmp_path):
    s = Settings(f"sqlite:///{tmp_path / 'b.db'}", tmp_path / "u", TOKEN)
    anon = TestClient(create_app(s, llm=get_llm("mock")), follow_redirects=False)
    assert anon.get("/dogruluk").status_code in (303, 401)
    assert anon.get("/dogruluk.csv").status_code in (303, 401)


def test_feedback_is_saved_trimmed_and_listed_for_admin(env):
    c, settings = env
    r = c.post(
        "/geri-bildirim",
        data={"kind": "hata", "message": "  Tutar yanlış okundu  ", "page": "/ui/documents/3"},
    )
    assert r.status_code == 303
    c.post("/geri-bildirim", data={"kind": "saçma", "message": "x" * 5000})
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        rows = s.query(Feedback).order_by(Feedback.id).all()
    assert rows[0].message == "Tutar yanlış okundu" and rows[0].kind == "hata"
    assert rows[1].kind == "oneri" and len(rows[1].message) == 2000
    assert "Tutar yanlış okundu" in c.get("/geri-bildirim").text
    assert "Mesaj boş" in c.post("/geri-bildirim", data={"message": "   "}, follow_redirects=True).text
    c.post(f"/geri-bildirim/{rows[0].id}/tamam")
    with sf() as s:
        assert s.get(Feedback, rows[0].id).done is True


def test_feedback_message_is_escaped(env):
    c, _ = env
    c.post("/geri-bildirim", data={"message": "<script>alert(1)</script>"})
    html = c.get("/geri-bildirim").text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def make_users(tmp_path):
    s = Settings(
        f"sqlite:///{tmp_path / 'u.db'}", tmp_path / "up", TOKEN, auth_mode="users",
        admin_username="yonetici", admin_password="cok-guclu-sifre-1", company_name="Test A.Ş.",
    )  # fmt: skip
    app = create_app(s, llm=get_llm("mock"))
    sf = make_session_factory(s.database_url)[1]
    with sf() as ses:
        accounts.create_user(ses, "izleyici", "izleyici-sifresi-1", "viewer")
    return app


def login(app, user, pw):
    c = TestClient(app, follow_redirects=False)
    c.post("/login", data={"username": user, "password": pw})
    return c


def test_viewer_can_send_feedback_but_not_see_others(tmp_path):
    app = make_users(tmp_path)
    admin = login(app, "yonetici", "cok-guclu-sifre-1")
    viewer = login(app, "izleyici", "izleyici-sifresi-1")
    assert viewer.post("/geri-bildirim", data={"message": "gizli not"}).status_code == 303
    assert "gizli not" not in viewer.get("/geri-bildirim").text
    assert "gizli not" in admin.get("/geri-bildirim").text
    assert viewer.post("/geri-bildirim/1/tamam").status_code in (303, 403)
    with make_session_factory(Settings(f"sqlite:///{tmp_path / 'u.db'}", tmp_path, TOKEN).database_url)[
        1
    ]() as s:
        assert s.query(Feedback).filter_by(done=True).count() == 0


@pytest.mark.parametrize("provider,shown", [("mock", False), ("ollama", False), ("openai", True)])
def test_llm_disclosure_banner_only_for_external_providers(tmp_path, provider, shown):
    class Fake:
        name = provider

        def __getattr__(self, item):
            return getattr(get_llm("mock"), item)

    s = Settings(f"sqlite:///{tmp_path / 'l.db'}", tmp_path / "u", TOKEN)
    c = TestClient(create_app(s, llm=Fake()), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    html = c.get("/belgeler").text
    assert ("Veri bildirimi" in html) is shown
    if shown:
        assert "maskelenmez" in html and provider in html


@pytest.mark.parametrize(
    "provider,text", [("ollama", "bu sunucudan dışarı gönderilmez"), ("gemini", "harici sağlayıcı")]
)
def test_system_page_says_where_the_data_goes(tmp_path, provider, text):
    class Fake:
        name = provider
        model = "qwen2.5:7b" if provider == "ollama" else "gemini-x"

        def __getattr__(self, item):
            return getattr(get_llm("mock"), item)

    s = Settings(f"sqlite:///{tmp_path / 'y.db'}", tmp_path / "u", TOKEN)
    c = TestClient(create_app(s, llm=Fake()), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    html = c.get("/sistem").text
    assert text in html and Fake.model in html
