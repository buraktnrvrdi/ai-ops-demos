"""Kullanıcı hesapları, roller, oturumlar, çerez güvenliği ve CSRF (Origin) kontrolü."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from docproc import accounts
from docproc.app import create_app
from docproc.db import AuditLog, Document, User, UserSession, make_session_factory
from docproc.settings import Settings
from shared.llm import get_llm

SAMPLE_PDF = next((Path(__file__).resolve().parents[2] / "sample-data" / "documents").glob("*.pdf"))
ADMIN_PW = "Yonetici-Sifre-1"
SERVICE_TOKEN = "servis-token"


def make_settings(tmp_path, **kw):
    base = dict(
        database_url=f"sqlite:///{tmp_path / 'a.db'}",
        upload_dir=tmp_path / "up",
        api_token=SERVICE_TOKEN,
        auth_mode="users",
        admin_username="yonetici",
        admin_password=ADMIN_PW,
        company_name="Marmara Gıda İthalat A.Ş.",
        team_enabled=True,
    )
    base.update(kw)
    return Settings(**base)


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def app(settings):
    return create_app(settings, llm=get_llm("mock"))


@pytest.fixture
def sessions(settings):
    return make_session_factory(settings.database_url)[1]


def client_for(app):
    return TestClient(app, follow_redirects=False)


def login(client, username="yonetici", password=ADMIN_PW):
    return client.post("/login", data={"username": username, "password": password})


@pytest.fixture
def admin(app):
    c = client_for(app)
    assert login(c).status_code == 303
    return c


def add_user(admin, username, role, password="Ozel-Sifre-123"):
    r = admin.post("/yonetim/kullanicilar", data={"username": username, "password": password, "role": role})
    assert r.status_code == 303
    return password


# ---- şifre özetleme ------------------------------------------------------------------------


def test_password_hash_is_salted_and_verifiable():
    a, b = accounts.hash_password("Sifre-123456"), accounts.hash_password("Sifre-123456")
    assert a != b and a.startswith("scrypt$") and "Sifre-123456" not in a
    assert accounts.verify_password("Sifre-123456", a) and not accounts.verify_password("yanlis", a)


@pytest.mark.parametrize("stored", ["", "duz-metin", "scrypt$x$y", "md5$1$2$3$aa$bb"])
def test_malformed_hash_never_verifies(stored):
    assert accounts.verify_password("herhangi", stored) is False


@pytest.mark.parametrize(
    ("password", "message"),
    [("kisa", "en az"), ("ali.veli.kullanici", "aynı olamaz"), (" bosluklu-sifre1 ", "boşlukla")],
)
def test_password_rules(password, message):
    with pytest.raises(accounts.AccountError, match=message):
        accounts.validate_password(password, "ali.veli.kullanici")


@pytest.mark.parametrize("name", ["ab", "Büyük Harf", "-baslangic", "x" * 41, "a b c"])
def test_username_rules(name):
    with pytest.raises(accounts.AccountError):
        accounts.validate_username(name)


# ---- giriş ve oturum -----------------------------------------------------------------------


def test_everything_requires_login_in_users_mode(app):
    c = client_for(app)
    for path in ("/", "/belgeler", "/eposta", "/sistem", "/hesabim", "/yonetim/kullanicilar"):
        r = c.get(path)
        assert r.status_code == 303 and r.headers["location"] == "/login", path
    assert c.get("/documents").status_code == 401


def test_login_form_asks_for_username_and_password(app):
    html = client_for(app).get("/login").text
    assert 'name="username"' in html and 'name="password"' in html and 'name="token"' not in html


def test_wrong_password_and_unknown_user_get_the_same_message(app):
    c = client_for(app)
    a = login(c, "yonetici", "yanlis-sifre-1")
    b = login(c, "yok.boyle.biri", "yanlis-sifre-1")
    assert a.status_code == b.status_code == 401
    assert "Kullanıcı adı veya şifre hatalı" in a.text and "Kullanıcı adı veya şifre hatalı" in b.text


def test_session_cookie_is_httponly_strict_and_stored_only_as_hash(app, sessions):
    c = client_for(app)
    r = login(c)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "oturum=" in cookie
    raw = c.cookies["oturum"]
    with sessions() as s:
        row = s.scalar(select(UserSession))
        assert row.token_hash != raw and raw not in row.token_hash and len(row.token_hash) == 64


def test_expired_session_is_rejected(app, sessions, admin):
    assert admin.get("/belgeler").status_code == 200
    with sessions() as s:
        row = s.scalar(select(UserSession))
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        s.commit()
    r = admin.get("/belgeler")
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_logout_ends_the_session_server_side(app, sessions, admin):
    cookie = admin.cookies["oturum"]
    assert admin.post("/logout").status_code == 303
    stale = client_for(app)
    stale.cookies.set("oturum", cookie)
    assert stale.get("/belgeler").status_code == 303
    with sessions() as s:
        assert s.scalar(select(UserSession)) is None


def test_service_token_still_works_but_shared_cookie_does_not(app):
    c = client_for(app)
    assert c.get("/documents", headers={"Authorization": f"Bearer {SERVICE_TOKEN}"}).status_code == 200
    c.cookies.set("api_token", SERVICE_TOKEN)  # demo kipinin paylaşımlı çerezi kullanıcı kipinde geçersiz
    assert c.get("/documents").status_code == 401
    assert c.get("/belgeler").status_code == 303


def test_login_lockout_applies_to_user_logins(tmp_path):
    c = client_for(create_app(make_settings(tmp_path, login_failures_per_minute=3), llm=get_llm("mock")))
    codes = [login(c, "yonetici", "yanlis-sifre-1").status_code for _ in range(3)]
    assert codes == [401, 401, 401]
    assert login(c).status_code == 429  # doğru şifre bile kilitli


# ---- ilk yönetici --------------------------------------------------------------------------


def test_without_admin_password_no_account_is_created_and_nothing_is_printed(tmp_path, capsys):
    """Şifre verilmediyse rastgele hesap açılmaz: ilk ziyarette kurulum sihirbazı hesabı oluşturur."""
    s = make_settings(tmp_path, admin_password="")
    c = client_for(create_app(s, llm=get_llm("mock")))
    assert "İLK YÖNETİCİ" not in capsys.readouterr().out
    assert c.get("/").headers["location"] == "/kurulum"
    assert login(c, "yonetici", "herhangi-bir-sifre-1").status_code == 401


def test_configured_admin_password_is_not_printed(tmp_path, capsys):
    create_app(make_settings(tmp_path), llm=get_llm("mock"))
    assert ADMIN_PW not in capsys.readouterr().out


# ---- roller --------------------------------------------------------------------------------


def test_admin_manages_users_and_roles_are_enforced(app, admin):
    add_user(admin, "ayse.inceleyici", "reviewer")
    add_user(admin, "can.izleyici", "viewer")
    page = admin.get("/yonetim/kullanicilar").text
    assert (
        "ayse.inceleyici" in page and "can.izleyici" in page and "Kullanıcılar" in admin.get("/ayarlar").text
    )

    reviewer = client_for(app)
    login(reviewer, "ayse.inceleyici", "Ozel-Sifre-123")
    assert reviewer.get("/yonetim/kullanicilar").status_code == 403
    assert "Kullanıcılar" not in reviewer.get("/ayarlar").text  # menüde de görünmez
    assert reviewer.get("/belgeler").status_code == 200


def test_viewer_can_read_but_not_change_anything(app, admin, tmp_path):
    add_user(admin, "can.izleyici", "viewer")
    pdf = next(
        (
            accounts.__file__
            and __import__("pathlib").Path(__file__).resolve().parents[2] / "sample-data" / "documents"
        ).glob("*.pdf")
    ).read_bytes()
    r = admin.post("/ui/upload", files={"file": ("a.pdf", pdf, "application/pdf")})
    doc_url = r.headers["location"].split("?")[0]

    viewer = client_for(app)
    login(viewer, "can.izleyici", "Ozel-Sifre-123")
    page = viewer.get(doc_url).text
    assert "Onayla" not in page and "readonly" in page  # düzenleme düğmeleri yok, alanlar salt okunur
    for action in ("approve", "reject", "save"):
        assert viewer.post(f"{doc_url}/{action}").status_code == 403, action
    assert viewer.post("/ui/upload", files={"file": ("a.pdf", pdf, "application/pdf")}).status_code == 403
    assert viewer.get("/export.csv").status_code == 200  # okuma serbest


def test_reviewer_actions_are_audited_under_their_own_name(app, admin, sessions):
    add_user(admin, "ayse.inceleyici", "reviewer")
    reviewer = client_for(app)
    login(reviewer, "ayse.inceleyici", "Ozel-Sifre-123")
    pdf = next(
        (__import__("pathlib").Path(__file__).resolve().parents[2] / "sample-data" / "documents").glob(
            "*.pdf"
        )
    ).read_bytes()
    reviewer.post("/ui/upload", files={"file": ("a.pdf", pdf, "application/pdf")})
    with sessions() as s:
        doc = s.scalar(select(Document))
        actors = {a.actor for a in s.scalars(select(AuditLog).where(AuditLog.document_id == doc.id))}
    assert actors == {"ayse.inceleyici"}


def note(response):
    """Yönlendirmedeki bildirim metni (URL kodundan çözülmüş)."""
    return unquote_plus(response.headers["location"])


def test_user_admin_rules(app, admin, sessions):
    add_user(admin, "ayse.inceleyici", "reviewer")
    weak = admin.post(
        "/yonetim/kullanicilar", data={"username": "x.yeni.kisi", "password": "kisa", "role": "viewer"}
    )
    assert "en az" in note(weak)
    dup = admin.post(
        "/yonetim/kullanicilar",
        data={"username": "ayse.inceleyici", "password": "Ozel-Sifre-123", "role": "viewer"},
    )
    assert "zaten" in note(dup)
    with sessions() as s:
        me = s.scalar(select(User).where(User.username == "yonetici"))
        ayse = s.scalar(select(User).where(User.username == "ayse.inceleyici"))
    # son etkin yönetici korunur
    assert "Son etkin" in note(admin.post(f"/yonetim/kullanicilar/{me.id}", data={"action": "pasif"}))
    demote = admin.post(f"/yonetim/kullanicilar/{me.id}", data={"action": "rol", "role": "viewer"})
    assert "Son etkin" in note(demote)
    # devre dışı bırakılan kullanıcının açık oturumu kapanır
    reviewer = client_for(app)
    login(reviewer, "ayse.inceleyici", "Ozel-Sifre-123")
    assert reviewer.get("/belgeler").status_code == 200
    admin.post(f"/yonetim/kullanicilar/{ayse.id}", data={"action": "pasif"})
    assert reviewer.get("/belgeler").status_code == 303
    assert login(client_for(app), "ayse.inceleyici", "Ozel-Sifre-123").status_code == 401
    with sessions() as s:  # kullanıcı yönetimi denetim kaydına yazıldı
        assert {"user_created", "user_updated"} <= {a.action for a in s.scalars(select(AuditLog))}


def test_changing_password_closes_all_sessions(app, admin):
    add_user(admin, "ayse.inceleyici", "reviewer")
    a, b = client_for(app), client_for(app)
    login(a, "ayse.inceleyici", "Ozel-Sifre-123")
    login(b, "ayse.inceleyici", "Ozel-Sifre-123")
    wrong = a.post("/hesabim/sifre", data={"current": "yanlis", "new": "Yeni-Sifre-456"})
    assert "hatalı" in note(wrong)
    r = a.post("/hesabim/sifre", data={"current": "Ozel-Sifre-123", "new": "Yeni-Sifre-456"})
    assert r.headers["location"] == "/login"
    assert b.get("/belgeler").status_code == 303  # diğer oturum da kapandı
    assert login(client_for(app), "ayse.inceleyici", "Yeni-Sifre-456").status_code == 303
    assert login(client_for(app), "ayse.inceleyici", "Ozel-Sifre-123").status_code == 401


# ---- çerez güvenliği ve CSRF ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("kw", "headers", "secure"),
    [
        ({}, {}, False),  # düz http
        ({"cookie_secure": "1"}, {}, True),  # zorla
        ({"trust_proxy": True}, {"x-forwarded-proto": "https"}, True),  # güvenilir vekil HTTPS diyor
        ({}, {"x-forwarded-proto": "https"}, False),  # vekile güvenilmiyorsa başlık yok sayılır
        ({"cookie_secure": "0", "trust_proxy": True}, {"x-forwarded-proto": "https"}, False),
    ],
)
def test_cookie_secure_flag(tmp_path, kw, headers, secure):
    c = client_for(create_app(make_settings(tmp_path, **kw), llm=get_llm("mock")))
    r = c.post("/login", data={"username": "yonetici", "password": ADMIN_PW}, headers=headers)
    assert ("secure" in r.headers["set-cookie"].lower().split("; ")) is secure


def test_cross_site_post_is_rejected_but_same_origin_and_service_calls_work(app, admin):
    evil = admin.post("/logout", headers={"origin": "https://evil.example"})
    assert evil.status_code == 403 and "reddedildi" in evil.text
    assert admin.post("/ui/upload", headers={"referer": "https://evil.example/sayfa"}).status_code == 403
    assert admin.get("/belgeler").status_code == 200  # oturum bozulmadı
    svc = client_for(app)
    ok = svc.get(
        "/documents", headers={"Authorization": f"Bearer {SERVICE_TOKEN}", "origin": "https://baska.example"}
    )
    assert ok.status_code == 200  # Bearer'lı servis istekleri Origin'e bakılmaz
    assert admin.post("/logout", headers={"origin": "http://testserver"}).status_code == 303  # aynı site


def test_forwarded_host_is_only_trusted_behind_a_trusted_proxy(tmp_path):
    for trusted, status in ((True, 303), (False, 403)):
        c = client_for(create_app(make_settings(tmp_path, trust_proxy=trusted), llm=get_llm("mock")))
        r = c.post(
            "/logout",
            headers={"origin": "https://panel.example.com", "x-forwarded-host": "panel.example.com"},
        )
        assert r.status_code == status


def test_token_mode_is_unchanged_for_the_demo(tmp_path):
    s = Settings(f"sqlite:///{tmp_path / 't.db'}", tmp_path / "u", "demo", demo_mode=True)
    c = client_for(create_app(s, llm=get_llm("mock")))
    assert 'name="token"' in c.get("/login").text
    assert c.post("/login", data={"token": "demo"}).status_code == 303
    assert c.get("/belgeler").status_code == 200 and "Kullanıcılar" not in c.get("/ayarlar").text
    assert c.get("/yonetim/kullanicilar").status_code == 404  # kullanıcı yönetimi yalnızca users kipinde


def test_referrer_policy_lets_browsers_send_a_real_origin_on_same_site_forms(app):
    """no-referrer olsaydı Chrome form POST'larında "Origin: null" gönderir ve CSRF kontrolü herkesi engellerdi."""
    r = client_for(app).get("/login")
    assert r.headers["referrer-policy"] == "same-origin"


def test_null_origin_is_rejected_but_a_missing_origin_is_not(app, admin):
    assert admin.post("/logout", headers={"origin": "null"}).status_code == 403  # kum havuzlu çerçeve vb.
    assert (
        admin.post("/logout").status_code == 303
    )  # Origin/Referer hiç yoksa (ör. script) SameSite çerezi korur


def test_user_mode_header_has_no_demo_label_but_token_mode_keeps_it(app, admin, tmp_path):
    page = admin.get("/").text
    assert "demo (sentetik veri)" not in page and "Marmara Gıda İthalat A.Ş." in page
    token_app = Settings(f"sqlite:///{tmp_path / 'k.db'}", tmp_path / "k", "t")
    c = client_for(create_app(token_app, llm=get_llm("mock")))
    c.post("/login", data={"token": "t"})
    assert "demo (sentetik veri)" not in c.get("/").text  # gerçek kullanımda test izi yok
    demo_app = Settings(f"sqlite:///{tmp_path / 'd.db'}", tmp_path / "d", "t", demo_mode=True)
    d = client_for(create_app(demo_app, llm=get_llm("mock")))
    d.post("/login", data={"token": "t"})
    assert "demo (sentetik veri)" in d.get("/").text and "Marmara Gıda İthalat A.Ş." in d.get("/").text


def test_company_name_and_note_are_configurable(tmp_path):
    s = make_settings(tmp_path, company_name="Örnek Gıda Ltd.", brand_note="Satın alma")
    c = client_for(create_app(s, llm=get_llm("mock")))
    login(c)
    page = c.get("/").text
    assert "Örnek Gıda Ltd. · Satın alma" in page and "<title>Genel bakış · Örnek Gıda Ltd.</title>" in page


def test_users_menu_is_hidden_for_single_user_installs_but_can_be_enabled(tmp_path):
    single = client_for(create_app(make_settings(tmp_path / "a", team_enabled=False), llm=get_llm("mock")))
    login(single)
    assert "Kullanıcılar" not in single.get("/ayarlar").text
    team = client_for(create_app(make_settings(tmp_path / "b"), llm=get_llm("mock")))
    login(team)
    assert "Kullanıcılar" in team.get("/ayarlar").text
