"""E-posta ayrıntı sayfasındaki 'Yeniden analiz et': posta kutusundan okur, e-posta ajanına verir, kayıt korunur."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from docproc import mailbox
from docproc.app import create_app
from docproc.integrations import ServiceUnavailable
from docproc.localagent import InProcessEmailAgent
from docproc.settings import Settings
from emailagent.settings import EmailSettings
from shared.llm import get_llm

TOKEN = "gizli-token"
MID = "<ornek-1@shopify.example>"
RAW = (
    b"Message-ID: <ornek-1@shopify.example>\r\nFrom: Shopify <billing@shopify.example>\r\n"
    b"Subject: Odeme basarisiz\r\nDate: Tue, 08 Dec 2026 09:00:00 +0000\r\n"
    b"Content-Type: text/plain; charset=utf-8\r\n\r\nOdemeniz basarisiz oldu, hesabinizi kontrol edin.\r\n"
)


class Agent(InProcessEmailAgent):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.reanalyzed, self.down = [], False

    def stats(self):
        return {}

    def emails(self, **_):
        return []

    def digest(self, tarih=None):
        return {}

    def email(self, email_id):
        return {
            "id": email_id, "message_id": MID, "konu": "Odeme basarisiz", "gonderen": "Shopify",
            "tarih": "2026-12-08", "dil": "tr", "kategori": "Spam", "oncelik": "düşük", "guven": 1.0,
            "ozet": "x", "aksiyon": "x", "insan": False, "nedenler": [], "varliklar": {},
            "maskelenen": {}, "ekler": [], "taslak": None, "kullanim": None, "kaynaklar": [],
        }  # fmt: skip

    def reanalyze_email(self, email_id, payload):
        if self.down:
            raise ServiceUnavailable("Servise ulaşılamadı")
        self.reanalyzed.append((email_id, payload))
        return {
            "email_id": email_id,
            "onceki": {"kategori": "spam", "oncelik": "düşük", "insan": True},
            "yeni": {"kategori": "bilgi", "oncelik": "normal", "insan": False},
            "taslak_korundu": False,
        }


def build(tmp_path, **imap):
    s = Settings(f"sqlite:///{tmp_path / 'p.db'}", tmp_path / "up", TOKEN)
    s = replace(s, **imap)
    es = EmailSettings(
        api_token=TOKEN, database_url=f"sqlite:///{tmp_path / 'e.db'}", draft_dir=tmp_path / "t"
    )
    agent = Agent(es, get_llm("mock"))
    c = TestClient(create_app(s, llm=get_llm("mock"), email_client=agent), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    return c, agent


IMAP = {"imap_host": "imap.example", "imap_user": "ben@firmam.example", "imap_password": "x"}


@pytest.fixture
def real(tmp_path):
    return build(tmp_path, **IMAP)


def test_button_is_shown_only_when_a_mailbox_is_connected(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with_box, _ = build(tmp_path / "a", **IMAP)
    without, _ = build(tmp_path / "b")
    assert "Yeniden analiz et" in with_box.get("/eposta/1").text
    assert "Yeniden analiz et" not in without.get("/eposta/1").text


def test_reanalyze_reads_mailbox_and_passes_account_to_the_agent(real, monkeypatch):
    c, agent = real
    seen = {}

    def fake_fetch(cfg, message_id, factory=None):
        seen["id"], seen["user"] = message_id, cfg.user
        return RAW

    monkeypatch.setattr(mailbox, "fetch_by_message_id", fake_fetch)
    r = c.post("/eposta/7/yeniden-analiz")
    assert r.status_code == 303 and r.headers["location"].startswith("/eposta/7")
    assert seen == {"id": MID, "user": "ben@firmam.example"}
    ((email_id, payload),) = agent.reanalyzed
    assert email_id == 7 and payload["message_id"] == MID and payload["account"] == "ben@firmam.example"
    assert "hesabinizi kontrol edin" in payload["body"]
    page = c.get(r.headers["location"]).text
    assert "kategori spam → bilgi" in page


def test_mail_not_in_inbox_gives_a_clear_message_and_changes_nothing(real, monkeypatch):
    c, agent = real
    monkeypatch.setattr(mailbox, "fetch_by_message_id", lambda *a, **k: None)
    r = c.post("/eposta/7/yeniden-analiz")
    assert (
        "gelen+kutusunda+bulunamad" in r.headers["location"]
        or "bulunamad" in c.get(r.headers["location"]).text
    )
    assert agent.reanalyzed == []


def test_mailbox_error_and_service_down_are_reported_not_raised(real, monkeypatch):
    c, agent = real

    def boom(*a, **k):
        raise mailbox.MailboxError("Posta sunucusu zamanında yanıt vermedi.")

    monkeypatch.setattr(mailbox, "fetch_by_message_id", boom)
    page = c.get(c.post("/eposta/7/yeniden-analiz").headers["location"]).text
    assert "Posta sunucusuna bağlanılamadı" in page and "zamanında yanıt vermedi" in page
    monkeypatch.setattr(mailbox, "fetch_by_message_id", lambda *a, **k: RAW)
    agent.down = True
    assert "Servise ulaşılamadı" in c.get(c.post("/eposta/7/yeniden-analiz").headers["location"]).text


def test_without_a_mailbox_it_refuses(tmp_path):
    c, agent = build(tmp_path)
    page = c.get(c.post("/eposta/7/yeniden-analiz").headers["location"]).text
    assert "gerçek posta kutusu (IMAP) bağlı olmalıdır" in page and agent.reanalyzed == []
