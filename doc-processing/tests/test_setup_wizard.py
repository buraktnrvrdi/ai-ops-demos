"""İlk kurulum sihirbazı: şirket + yönetici hesabı, yetki, tekrar kurulamama, şirket bilgisinin yapay zekâya gitmesi."""

import pytest
from fastapi.testclient import TestClient

from docproc import accounts, integrations
from docproc.app import create_app
from docproc.db import make_session_factory
from docproc.settings import Settings
from docproc.setup import username_from
from shared.llm import get_llm

KEY = "uzun-rastgele-kurulum-anahtari-123"
FORM = {
    "sirket": "Deniz Gıda Ltd.", "faaliyet": "Zeytinyağı ihracatı.", "ad_soyad": "Burak Tanrıverdi",
    "unvan": "Satış Müdürü", "eposta": "satis@denizgida.example", "kullanici": "",
    "sifre": "Guclu-sifre-12345", "sifre2": "Guclu-sifre-12345", "anahtar": KEY,
}  # fmt: skip


def settings(tmp_path, **kw):
    return Settings(f"sqlite:///{tmp_path / 'a.db'}", tmp_path / "up", KEY, auth_mode="users", **kw)


@pytest.fixture
def fresh(tmp_path):
    return create_app(settings(tmp_path), llm=get_llm("mock"))


def web(app, **kw):
    return TestClient(app, follow_redirects=False, **kw)


def test_first_visit_goes_to_the_setup_wizard_and_it_has_no_test_leftovers(fresh):
    c = web(fresh)
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/kurulum"
    page = c.get("/kurulum").text
    assert "Hoş geldiniz" in page and "Şirket adı" in page and "Yönetici hesabı" in page
    assert "Kurulum anahtarı" in page  # yerel olmayan erişimde anahtar istenir
    for leftover in ("Marmara", "demo", "sentetik", "Mailpit", "n8n"):
        assert leftover not in page, leftover


def test_setup_creates_company_and_admin_and_logs_in(fresh):
    c = web(fresh)
    r = c.post("/kurulum", data=FORM)
    assert r.status_code == 303 and r.headers["location"] == "/?hosgeldin=1"
    assert "oturum" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    home = c.get("/").text
    assert "Deniz Gıda Ltd." in home and "demo (sentetik veri)" not in home
    assert "Şirket bilgileri" in home  # yönetici menüsünde
    form = c.get("/sirket").text
    assert "Zeytinyağı ihracatı." in form and "Satış Müdürü" in form and "satis@denizgida.example" in form
    # kullanıcı adı addan türetildi ve o hesapla yeniden girilebilir
    other = web(fresh)
    assert (
        other.post("/login", data={"username": "burak.tanriverdi", "password": FORM["sifre"]}).status_code
        == 303
    )


def test_setup_cannot_be_run_twice(fresh):
    c = web(fresh)
    c.post("/kurulum", data=FORM)
    again = web(fresh)
    assert again.get("/kurulum").headers["location"] == "/"
    second = again.post("/kurulum", data=FORM | {"sirket": "Kötü Niyet A.Ş.", "kullanici": "saldirgan"})
    assert second.status_code == 303 and second.headers["location"] == "/"
    assert (
        web(fresh).post("/login", data={"username": "saldirgan", "password": FORM["sifre"]}).status_code
        == 401
    )


@pytest.mark.parametrize(
    ("changes", "status", "message"),
    [
        ({"anahtar": "yanlis"}, 403, "Kurulum anahtarı hatalı"),
        ({"anahtar": ""}, 403, "Kurulum anahtarı hatalı"),
        ({"sifre2": "baska-bir-sifre-12"}, 400, "Şifreler aynı değil"),
        ({"sifre": "kisa", "sifre2": "kisa"}, 400, "en az 10 karakter"),
        ({"sirket": "  "}, 400, "Şirket adı gerekli"),
        ({"ad_soyad": ""}, 400, "Adınızı ve soyadınızı"),
        ({"eposta": "bozuk"}, 400, "E-posta adresi geçerli görünmüyor"),
    ],
)
def test_invalid_setup_is_rejected_and_nothing_is_created(fresh, changes, status, message):
    c = web(fresh)
    r = c.post("/kurulum", data=FORM | changes)
    assert r.status_code == status and message in r.text
    assert "Guclu-sifre-12345" not in r.text  # şifre forma geri yazılmaz
    assert c.get("/").headers["location"] == "/kurulum"  # hâlâ kurulmadı


def test_remote_setup_is_refused_while_the_default_token_is_unchanged(tmp_path):
    app = create_app(
        Settings(f"sqlite:///{tmp_path / 'b.db'}", tmp_path / "up", "change-me", auth_mode="users"),
        llm=get_llm("mock"),
    )
    r = web(app).post("/kurulum", data=FORM | {"anahtar": "change-me"})
    assert r.status_code == 403 and "API_TOKEN" in r.text


def test_local_access_needs_no_key_but_a_proxied_request_does(fresh):
    local = TestClient(fresh, follow_redirects=False, client=("127.0.0.1", 50000))
    assert "Kurulum anahtarı" not in local.get("/kurulum").text
    proxied = local.post("/kurulum", data=FORM | {"anahtar": ""}, headers={"x-forwarded-for": "203.0.113.9"})
    assert proxied.status_code == 403  # vekil arkasından gelen "yerel" istek anahtarsız kurulamaz
    ok = local.post("/kurulum", data=FORM | {"anahtar": ""})
    assert ok.status_code == 303 and ok.headers["location"] == "/?hosgeldin=1"


def test_service_calls_with_the_api_token_are_not_blocked_before_setup(fresh):
    r = web(fresh).get("/documents", headers={"Authorization": f"Bearer {KEY}"})
    assert r.status_code == 200
    assert web(fresh).get("/health").status_code == 200


def test_existing_admin_without_company_is_asked_for_it_once(tmp_path):
    s = settings(tmp_path, admin_password="Yonetici-sifre-123")  # ADMIN_PASSWORD ile kurulmuş sunucu
    app = create_app(s, llm=get_llm("mock"))
    sf = make_session_factory(s.database_url)[1]
    with sf() as ses:
        accounts.create_user(ses, "izleyici", "izleyici-sifresi-1", "viewer")
    admin = web(app)
    admin.post("/login", data={"username": "yonetici", "password": "Yonetici-sifre-123"})
    r = admin.get("/belgeler")
    assert r.status_code == 303 and r.headers["location"] == "/sirket?ilk=1"
    assert "Devam etmeden önce şirket bilgilerinizi girin" in admin.get("/sirket?ilk=1").text
    assert admin.post("/sirket", data={"sirket": ""}).status_code == 400
    saved = admin.post("/sirket", data={"sirket": "Deniz Gıda Ltd.", "ad_soyad": "Ayşe Kaya"})
    assert saved.status_code == 303
    assert admin.get("/belgeler").status_code == 200  # artık engel yok
    viewer = web(app)
    viewer.post("/login", data={"username": "izleyici", "password": "izleyici-sifresi-1"})
    assert viewer.get("/sirket").status_code == 403  # yalnızca yönetici


def test_company_name_from_env_skips_the_company_step(tmp_path):
    app = create_app(
        settings(tmp_path, admin_password="Yonetici-sifre-123", company_name="Env Şirketi A.Ş."),
        llm=get_llm("mock"),
    )
    c = web(app)
    c.post("/login", data={"username": "yonetici", "password": "Yonetici-sifre-123"})
    assert c.get("/belgeler").status_code == 200 and "Env Şirketi A.Ş." in c.get("/").text
    assert app.state.company_ai == {"name": "Env Şirketi A.Ş."}


def test_token_and_demo_modes_have_no_wizard(tmp_path):
    token = create_app(Settings(f"sqlite:///{tmp_path / 't.db'}", tmp_path / "t", KEY), llm=get_llm("mock"))
    assert web(token).get("/").headers["location"] == "/login"
    assert web(token).get("/kurulum").status_code == 404


def test_saved_company_reaches_the_email_agent_with_every_request(fresh, monkeypatch):
    sent = []

    def fake_request(method, url, token=None, body=None, timeout=None):
        sent.append((url, body))
        return b'{"email_id": 1, "duplicate": false}'

    monkeypatch.setattr(integrations, "_request", fake_request)
    client = integrations.EmailAgentClient("http://email-agent", KEY)
    assert client.process_email({"message_id": "<a@x>", "subject": "s", "body": "b"}) == {
        "email_id": 1,
        "duplicate": False,
    }
    assert "company" not in sent[-1][1]  # kurulum öncesi şirket yok
    client.company_source = lambda: fresh.state.company_ai
    web(fresh).post("/kurulum", data=FORM)
    client.process_email({"message_id": "<a@x>", "subject": "s", "body": "b"})
    company = sent[-1][1]["company"]
    assert company["name"] == "Deniz Gıda Ltd." and company["sender_name"] == "Burak Tanrıverdi"
    assert company["about"] == "Zeytinyağı ihracatı." and company["sender_email"] == "satis@denizgida.example"


def test_username_is_derived_from_the_full_name():
    assert username_from("Burak Tanrıverdi") == "burak.tanriverdi"
    assert username_from("  Şule Çağlar-Öztürk ") == "sule.caglar.ozturk"
    assert username_from("!!!") == ""
