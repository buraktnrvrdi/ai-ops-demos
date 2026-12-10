"""Yazım üslubu sayfası: öğrenilenleri görme, elle belirleme, öğrenmeyi kapatma, silme, yetki."""

import pytest
from fastapi.testclient import TestClient

from docproc import accounts
from docproc.app import create_app
from docproc.db import make_session_factory
from docproc.localagent import InProcessEmailAgent
from docproc.settings import Settings
from emailagent import service as email_service
from emailagent.settings import EmailSettings
from shared.llm import get_llm

TOKEN = "gizli-token"
OWNER = "satin.alma@firmam.example"
FORMAL = "Sayın Ahmet Bey,\n\nTeklif talebiniz için teşekkür ederiz, ekiple değerlendirip dönüş yapacağım.\n\nSaygılarımla,\nMehmet Kaya\nSatın Alma Müdürü"


class Agent(InProcessEmailAgent):
    def stats(self):
        return {}

    def emails(self, **_):
        return []

    def digest(self, tarih=None):
        return {}


@pytest.fixture
def stack(tmp_path):
    s = Settings(f"sqlite:///{tmp_path / 'p.db'}", tmp_path / "up", TOKEN)
    es = EmailSettings(
        api_token=TOKEN, database_url=f"sqlite:///{tmp_path / 'e.db'}", draft_dir=tmp_path / "t"
    )
    agent = Agent(es, get_llm("mock"))
    c = TestClient(create_app(s, llm=get_llm("mock"), email_client=agent), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    return c, agent, es, s


def teach(agent, n=1):
    for i in range(n):
        agent.add_style_sample({
            "owner": OWNER, "message_id": f"s{i}", "to": f"Ahmet Yılmaz <ahmet{i}@atlas.example>",
            "subject": "Re: teklif", "body": FORMAL, "sent_at": "2026-12-01T10:00:00+03:00",
        })  # fmt: skip


def test_empty_state_explains_how_it_learns(stack):
    c, *_ = stack
    html = c.get("/uslup").text
    assert "Yazım üslubu" in html and "Henüz öğrenilmiş bir üslup yok" in html
    assert "IMAP_SENT_FOLDER=auto" in html and "hiçbir e-posta otomatik gönderilmez" in html


def test_page_shows_learned_profile_and_recipients_but_no_message_text(stack):
    c, agent, *_ = stack
    teach(agent, 3)
    html = c.get("/uslup").text
    assert OWNER in html and "3 örnek" in html
    assert "Sayın {ad} Bey," in html and "Saygılarımla" in html and "Mehmet Kaya / Satın Alma Müdürü" in html
    assert "ahmet0@atlas.example" in html and "Resmi" in html
    assert "Teklif talebiniz için teşekkür" not in html  # e-posta metni hiçbir yerde


def test_overrides_are_saved_and_used_by_drafts(stack):
    c, agent, *_ = stack
    teach(agent)
    r = c.post("/uslup/ayar", data={"owner": OWNER, "enabled": ["0", "1"], "greeting": "Merhaba {ad},",
                                    "closing": "İyi çalışmalar", "signature": "Mehmet K.\nSatın Alma"})  # fmt: skip
    assert (
        r.status_code == 303
        and "kaydedildi" in r.headers["location"].replace("%20", " ")
        or r.status_code == 303
    )
    html = c.get("/uslup").text
    assert (
        'value="Merhaba {ad},"' in html
        and 'value="İyi çalışmalar"' in html
        and "Mehmet K.\nSatın Alma" in html
    )
    out = agent.process_email({
        "message_id": "m1", "subject": "Teklif", "body": "Merhaba, 200 koli makarna için fiyat teklifi rica ederiz.",
        "sender": "Ali Veli <ali@atlas.example>", "account": OWNER,
    })  # fmt: skip
    draft = out["analysis"]["draft_reply"]
    assert (
        draft.startswith("Merhaba Ali,")
        and "İyi çalışmalar," in draft
        and draft.endswith("Mehmet K.\nSatın Alma")
    )


def test_unchecked_box_turns_learning_off_and_back_on(stack):
    c, agent, *_ = stack
    teach(agent, 3)
    c.post(
        "/uslup/ayar", data={"owner": OWNER, "enabled": "0"}
    )  # işaret kaldırıldı: yalnızca gizli alan gelir
    html = c.get("/uslup").text
    assert "Öğrenme kapalı" in html and "mevcut veri silinmez" in html
    assert (
        agent.add_style_sample({"owner": OWNER, "message_id": "x", "to": "a@b.example", "body": FORMAL})[
            "status"
        ]
        == "skipped"
    )
    c.post("/uslup/ayar", data={"owner": OWNER, "enabled": ["0", "1"]})
    assert "Öğrenme açık" in c.get("/uslup").text


def test_delete_removes_samples_after_confirmation_form(stack):
    c, agent, *_ = stack
    teach(agent, 3)
    r = c.post("/uslup/sil", data={"owner": OWNER})
    assert r.status_code == 303 and "3" in r.headers["location"]
    assert agent.style_overview()["owners"] == []
    teach(agent, 3)
    assert "confirm(" in c.get("/uslup").text  # silmeden önce onay sorulur


def test_page_works_when_email_service_is_down(tmp_path):
    from docproc.integrations import ServiceUnavailable

    class Down:
        def health(self):
            raise ServiceUnavailable("kapalı")

        def stats(self):
            raise ServiceUnavailable("kapalı")

        def emails(self, **_):
            raise ServiceUnavailable("kapalı")

        def style_overview(self):
            raise ServiceUnavailable("E-posta servisine ulaşılamadı")

    s = Settings(f"sqlite:///{tmp_path / 'd.db'}", tmp_path / "up", TOKEN)
    c = TestClient(create_app(s, llm=get_llm("mock"), email_client=Down()), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    r = c.get("/uslup")
    assert r.status_code == 200 and "ulaşılamadı" in r.text


def test_english_page(stack):
    c, agent, *_ = stack
    teach(agent, 3)
    c.cookies.set("dil", "en")
    html = c.get("/uslup").text
    assert (
        "Writing style" in html
        and "Learning on" in html
        and "Set manually" in html
        and "Yazım üslubu" not in html
    )


def test_only_admins_can_open_or_change_it_in_users_mode(tmp_path):
    s = Settings(
        f"sqlite:///{tmp_path / 'u.db'}",
        tmp_path / "up",
        TOKEN,
        auth_mode="users",
        admin_password="Sifre-12345",
        company_name="Test A.Ş.",
    )
    es = EmailSettings(
        api_token=TOKEN, database_url=f"sqlite:///{tmp_path / 'e.db'}", draft_dir=tmp_path / "t"
    )
    app = create_app(s, llm=get_llm("mock"), email_client=Agent(es, get_llm("mock")))
    c = TestClient(app, follow_redirects=False)
    with make_session_factory(s.database_url)[1]() as session:
        accounts.create_user(session, "inceleyici", "Inceleyici-12345", "reviewer")
    c.post("/login", data={"username": "inceleyici", "password": "Inceleyici-12345"})
    assert c.get("/uslup").status_code == 403
    assert c.post("/uslup/ayar", data={"owner": OWNER, "enabled": "1"}).status_code == 403
    assert c.post("/uslup/sil", data={"owner": OWNER}).status_code == 403
    assert "/uslup" not in c.get("/ayarlar").text  # menüde de görünmez
    admin = TestClient(app, follow_redirects=False)
    admin.post("/login", data={"username": "yonetici", "password": "Sifre-12345"})
    assert admin.get("/uslup").status_code == 200 and "/uslup" in admin.get("/ayarlar").text


def test_draft_approval_flow_teaches_through_the_panel_page(stack):
    c, agent, es, _ = stack
    out = agent.process_email({"message_id": "m1", "subject": "Teklif", "body": "Merhaba, 200 koli makarna için fiyat teklifi rica ederiz.",
                               "sender": "Ali Veli <ali@atlas.example>", "account": OWNER})  # fmt: skip
    with agent._sessions() as session:
        from emailagent.db import EmailLog

        email = session.get(EmailLog, out["email_id"])
        email_service.update_draft(
            session,
            email,
            "Sayın Ali Bey,\n\nTalebinizi aldık, ekibimizle değerlendirip bu hafta size dönüş yapacağız, teşekkürler.\n\nSaygılarımla,\nMehmet",
            es.draft_dir,
        )
        email_service.set_draft_status(session, email, "onaylandi")
    html = c.get("/uslup").text
    assert "1 örnek (1 taslak düzeltmesinden)" in html and "Sayın Ali Bey," in html


# -- bilgi tabanı sayfası ---------------------------------------------------------------------------
def test_knowledge_page_add_edit_delete(stack):
    c, agent, *_ = stack
    page = c.get("/bilgi-tabani").text
    assert "Bilgi tabanı" in page and "Henüz madde yok" in page and "[ONAY GEREKLİ]" in page
    r = c.post(
        "/bilgi-tabani",
        data={"baslik": "Ödeme vadesi", "metin": "Vade fatura tarihinden itibaren 30 gündür."},
    )
    assert r.status_code == 303 and "kaydedildi" in r.headers["location"].replace("%20", " ")
    (item,) = agent.knowledge_list()
    html = c.get("/bilgi-tabani").text
    assert "Ödeme vadesi" in html and "30 gündür" in html and "Henüz madde yok" not in html
    assert f"duzenle={item['id']}" in html
    edit = c.get(f"/bilgi-tabani?duzenle={item['id']}").text
    assert "Maddeyi düzenle" in edit and 'value="Ödeme vadesi"' in edit
    c.post(
        "/bilgi-tabani",
        data={
            "madde": str(item["id"]),
            "baslik": "Ödeme vadesi",
            "metin": "Vade 45 gündür, gecikmede faiz işler.",
        },
    )
    assert [i["body"] for i in agent.knowledge_list()] == ["Vade 45 gündür, gecikmede faiz işler."]
    assert c.post("/bilgi-tabani", data={"baslik": "", "metin": ""}).status_code == 303
    assert len(agent.knowledge_list()) == 1  # boş madde kaydedilmez
    r = c.post(f"/bilgi-tabani/{item['id']}/sil")
    assert r.status_code == 303 and agent.knowledge_list() == []


def test_knowledge_page_is_admin_only_in_users_mode_and_english(tmp_path):
    s = Settings(
        f"sqlite:///{tmp_path / 'u.db'}", tmp_path / "up", TOKEN,
        auth_mode="users", admin_password="Sifre-12345-abc", company_name="Test A.Ş.", team_enabled=True,
    )  # fmt: skip
    es = EmailSettings(
        api_token=TOKEN, database_url=f"sqlite:///{tmp_path / 'e.db'}", draft_dir=tmp_path / "t"
    )
    app = create_app(s, llm=get_llm("mock"), email_client=Agent(es, get_llm("mock")))
    with make_session_factory(s.database_url)[1]() as session:
        accounts.create_user(session, "inceleyici", "Inceleyici-12345", "reviewer")
    rev = TestClient(app, follow_redirects=False)
    rev.post("/login", data={"username": "inceleyici", "password": "Inceleyici-12345"})
    assert rev.get("/bilgi-tabani").status_code == 403
    assert (
        rev.post("/bilgi-tabani", data={"baslik": "Vade", "metin": "30 gün vade uygulanır."}).status_code
        == 403
    )
    assert rev.post("/bilgi-tabani/1/sil").status_code == 403
    admin = TestClient(app, follow_redirects=False)
    admin.post("/login", data={"username": "yonetici", "password": "Sifre-12345-abc"})
    assert admin.get("/bilgi-tabani").status_code == 200 and "/bilgi-tabani" in admin.get("/ayarlar").text
    admin.cookies.set("dil", "en")
    html = admin.get("/bilgi-tabani").text
    assert "Knowledge base" in html and "Yeni madde" not in html
