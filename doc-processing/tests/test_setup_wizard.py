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
    "sifre": "Guclu-sifre-12345", "sifre2": "Guclu-sifre-12345",
}  # fmt: skip


def settings(tmp_path, **kw):
    return Settings(f"sqlite:///{tmp_path / 'a.db'}", tmp_path / "up", KEY, auth_mode="users", **kw)


@pytest.fixture
def fresh(tmp_path):
    return create_app(settings(tmp_path), llm=get_llm("mock"))


def form(app, **changes):
    """Geçerli kurulum formu; kurulum kodu uygulamadan (sunucu günlüğündeki kod) alınır."""
    return FORM | {"anahtar": app.state.setup_code} | changes


def web(app, **kw):
    return TestClient(app, follow_redirects=False, **kw)


def test_first_visit_goes_to_the_setup_wizard_and_it_has_no_test_leftovers(fresh):
    c = web(fresh)
    r = c.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/kurulum"
    page = c.get("/kurulum").text
    assert "Hoş geldiniz" in page and "Şirket adı" in page and "Yönetici hesabı" in page
    assert "Kurulum kodu" in page  # yerel olmayan erişimde kod istenir
    for leftover in ("Marmara", "demo", "sentetik", "Mailpit", "n8n"):
        assert leftover not in page, leftover


def test_setup_creates_company_and_admin_and_logs_in(fresh):
    c = web(fresh)
    r = c.post("/kurulum", data=form(fresh))
    assert r.status_code == 303 and r.headers["location"] == "/?hosgeldin=1"
    assert "oturum" in r.headers["set-cookie"] and "HttpOnly" in r.headers["set-cookie"]
    home = c.get("/").text
    assert "Deniz Gıda Ltd." in home and "demo (sentetik veri)" not in home
    assert "/ayarlar" in home and "Şirket bilgileri" in c.get("/ayarlar").text  # Ayarlar sayfasında
    company_page = c.get("/sirket").text
    assert (
        "Zeytinyağı ihracatı." in company_page
        and "Satış Müdürü" in company_page
        and "satis@denizgida.example" in company_page
    )
    # kullanıcı adı addan türetildi ve o hesapla yeniden girilebilir
    other = web(fresh)
    assert (
        other.post("/login", data={"username": "burak.tanriverdi", "password": FORM["sifre"]}).status_code
        == 303
    )


def test_setup_cannot_be_run_twice(fresh):
    c = web(fresh)
    c.post("/kurulum", data=form(fresh))
    again = web(fresh)
    assert again.get("/kurulum").headers["location"] == "/"
    second = again.post("/kurulum", data=form(fresh, sirket="Kötü Niyet A.Ş.", kullanici="saldirgan"))
    assert second.status_code == 303 and second.headers["location"] == "/"
    assert (
        web(fresh).post("/login", data={"username": "saldirgan", "password": FORM["sifre"]}).status_code
        == 401
    )


@pytest.mark.parametrize(
    ("changes", "status", "message"),
    [
        ({"anahtar": "yanlis"}, 403, "Kurulum kodu hatalı"),
        ({"anahtar": ""}, 403, "Kurulum kodu hatalı"),
        ({"sifre2": "baska-bir-sifre-12"}, 400, "Şifreler aynı değil"),
        ({"sifre": "kisa", "sifre2": "kisa"}, 400, "en az 10 karakter"),
        ({"sirket": "  "}, 400, "Şirket adı gerekli"),
        ({"ad_soyad": ""}, 400, "Adınızı ve soyadınızı"),
        ({"eposta": "bozuk"}, 400, "E-posta adresi geçerli görünmüyor"),
    ],
)
def test_invalid_setup_is_rejected_and_nothing_is_created(fresh, changes, status, message):
    c = web(fresh)
    r = c.post("/kurulum", data=form(fresh, **changes))
    assert r.status_code == status and message in r.text
    assert "Guclu-sifre-12345" not in r.text  # şifre forma geri yazılmaz
    assert c.get("/").headers["location"] == "/kurulum"  # hâlâ kurulmadı


def test_local_access_needs_no_key_but_a_proxied_request_does(fresh):
    local = TestClient(fresh, follow_redirects=False, client=("127.0.0.1", 50000))
    assert "Kurulum kodu" not in local.get("/kurulum").text
    proxied = local.post("/kurulum", data=form(fresh, anahtar=""), headers={"x-forwarded-for": "203.0.113.9"})
    assert proxied.status_code == 403  # vekil arkasından gelen "yerel" istek anahtarsız kurulamaz
    ok = local.post("/kurulum", data=form(fresh, anahtar=""))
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
    web(fresh).post("/kurulum", data=form(fresh))
    client.process_email({"message_id": "<a@x>", "subject": "s", "body": "b"})
    company = sent[-1][1]["company"]
    assert company["name"] == "Deniz Gıda Ltd." and company["sender_name"] == "Burak Tanrıverdi"
    assert company["about"] == "Zeytinyağı ihracatı." and company["sender_email"] == "satis@denizgida.example"


def test_username_is_derived_from_the_full_name():
    assert username_from("Burak Tanrıverdi") == "burak.tanriverdi"
    assert username_from("  Şule Çağlar-Öztürk ") == "sule.caglar.ozturk"
    assert username_from("!!!") == ""


# -- tek kullanımlık kurulum kodu ---------------------------------------------------------------------
def test_setup_code_is_printed_once_at_startup_and_is_not_the_service_token(tmp_path, capsys):
    app = create_app(settings(tmp_path), llm=get_llm("mock"))
    out = capsys.readouterr().out
    code = app.state.setup_code
    assert "KURULUM KODU" in out and code in out and "/kurulum" in out
    assert len(code) == 14 and code.count("-") == 2 and code != KEY
    assert KEY not in out  # servis anahtarı günlüğe yazılmaz
    r = web(app).post("/kurulum", data=FORM | {"anahtar": KEY})
    assert r.status_code == 403  # API_TOKEN kurulum kodu yerine geçmez


def test_code_is_forgiving_about_case_and_dashes_but_single_use(fresh):
    code = fresh.state.setup_code
    sloppy = code.lower().replace("-", " ")
    r = web(fresh).post("/kurulum", data=FORM | {"anahtar": sloppy})
    assert r.status_code == 303
    assert fresh.state.setup_code is None  # kurulum bitti: kod ölü
    late = web(fresh).post("/kurulum", data=FORM | {"anahtar": code, "kullanici": "ikinci.kisi"})
    assert late.headers["location"] == "/"  # kurulu sistemde yeniden kurulamaz


def test_ten_wrong_codes_invalidate_the_code(fresh, capsys):
    old = fresh.state.setup_code
    capsys.readouterr()
    c = web(fresh)
    for _ in range(10):
        assert c.post("/kurulum", data=FORM | {"anahtar": "YANLIS-KOD-0000"}).status_code == 403
    assert fresh.state.setup_code != old and fresh.state.setup_code in capsys.readouterr().out
    assert c.post("/kurulum", data=FORM | {"anahtar": old}).status_code == 403  # eski kod artık geçersiz
    assert c.post("/kurulum", data=form(fresh)).status_code == 303  # yeni kodla kurulur


def test_no_code_is_issued_when_the_admin_comes_from_env(tmp_path, capsys):
    app = create_app(settings(tmp_path, admin_password="Yonetici-sifre-123"), llm=get_llm("mock"))
    assert "KURULUM KODU" not in capsys.readouterr().out and not getattr(app.state, "setup_code", None)


# -- şifre belirleme / sıfırlama bağlantısı -----------------------------------------------------------
@pytest.fixture
def installed(tmp_path):
    s = settings(tmp_path)
    app = create_app(s, llm=get_llm("mock"))
    web(app).post("/kurulum", data=form(app))
    return app, s


def reset_link(s):
    from docproc import sifre_sifirla

    return sifre_sifirla.run(s, None)


def test_reset_command_makes_a_single_use_link_that_sets_a_new_password(installed):
    app, s = installed
    link = reset_link(s)
    assert link.startswith("http://localhost:8000/sifre-sifirla/")
    path = link.removeprefix("http://localhost:8000")
    old_session = web(app)
    old_session.post("/login", data={"username": "burak.tanriverdi", "password": FORM["sifre"]})
    page = web(app).get(path)
    assert page.status_code == 200 and "burak.tanriverdi" in page.text and "Şifre belirle" in page.text
    done = web(app).post(path, data={"sifre": "Yepyeni-sifre-9876", "sifre2": "Yepyeni-sifre-9876"})
    assert done.status_code == 303 and "oturum" in done.headers["set-cookie"]
    assert (
        web(app)
        .post("/login", data={"username": "burak.tanriverdi", "password": "Yepyeni-sifre-9876"})
        .status_code
        == 303
    )
    assert (
        web(app).post("/login", data={"username": "burak.tanriverdi", "password": FORM["sifre"]}).status_code
        == 401
    )
    assert old_session.get("/belgeler").status_code == 303  # eski oturum kapandı
    assert web(app).get(path).status_code == 410  # bağlantı bir kez kullanılır
    assert (
        web(app)
        .post(path, data={"sifre": "Baska-sifre-1234567", "sifre2": "Baska-sifre-1234567"})
        .status_code
        == 410
    )


def test_weak_or_mismatched_password_does_not_burn_the_link(installed):
    app, s = installed
    path = reset_link(s).removeprefix("http://localhost:8000")
    c = web(app)
    assert "en az 10 karakter" in c.post(path, data={"sifre": "kisa", "sifre2": "kisa"}).text
    assert "Şifreler aynı değil" in c.post(path, data={"sifre": "Yepyeni-sifre-9876", "sifre2": "x"}).text
    assert (
        c.post(path, data={"sifre": "Yepyeni-sifre-9876", "sifre2": "Yepyeni-sifre-9876"}).status_code == 303
    )


def test_a_new_link_replaces_the_old_one_and_expired_links_die(installed):
    from datetime import UTC, datetime, timedelta

    from docproc.db import PasswordReset

    app, s = installed
    first = reset_link(s).removeprefix("http://localhost:8000")
    second = reset_link(s).removeprefix("http://localhost:8000")
    assert web(app).get(first).status_code == 410 and web(app).get(second).status_code == 200
    with make_session_factory(s.database_url)[1]() as ses:
        row = ses.query(PasswordReset).one()
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        ses.commit()
    assert web(app).get(second).status_code == 410
    assert "geçersiz" in web(app).get(second).text.lower() or "süresi dolmuş" in web(app).get(second).text


def test_link_is_stored_only_as_a_hash_and_unknown_tokens_fail(installed):
    from docproc.db import PasswordReset

    app, s = installed
    raw = reset_link(s).rsplit("/", 1)[1]
    with make_session_factory(s.database_url)[1]() as ses:
        assert raw not in ses.query(PasswordReset).one().token_hash
    assert web(app).get("/sifre-sifirla/uydurma-bir-kod").status_code == 410


def test_reset_command_needs_a_clear_target(tmp_path):
    from docproc import sifre_sifirla

    s = settings(tmp_path)
    create_app(s, llm=get_llm("mock"))  # kurulum yapılmadı: kullanıcı yok
    with pytest.raises(SystemExit, match="bulunamadı"):
        sifre_sifirla.run(s, None)
    with make_session_factory(s.database_url)[1]() as ses:
        accounts.create_user(ses, "bir.kisi", "Birinci-sifre-1234", "admin")
        accounts.create_user(ses, "iki.kisi", "Ikinci-sifre-12345", "reviewer")
    with pytest.raises(SystemExit, match="--kullanici"):
        sifre_sifirla.run(s, None)
    assert "/sifre-sifirla/" in sifre_sifirla.run(s, "iki.kisi")


def test_dashboard_greets_the_owner_by_first_name_not_username(installed):
    app, _ = installed
    c = web(app)
    c.post("/login", data={"username": "burak.tanriverdi", "password": FORM["sifre"]})
    page = c.get("/").text
    assert "Burak</h1>" in page and "burak.tanriverdi</h1>" not in page
