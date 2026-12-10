"""İki adımlı doğrulama (TOTP), kurtarma kodları, giriş kayıtları."""

import re
import time

import pytest
from fastapi.testclient import TestClient

from docproc import accounts, sifre_sifirla
from docproc.app import create_app
from docproc.db import make_session_factory
from docproc.settings import Settings
from shared.llm import get_llm

PW = "Yonetici-sifre-123"


def totp_now(secret: str, shift: int = 0) -> str:
    return accounts.totp_code(secret, int(time.time() // 30) + shift)


@pytest.fixture
def env(tmp_path):
    s = Settings(
        f"sqlite:///{tmp_path / 'p.db'}", tmp_path / "up", "servis-anahtari",
        auth_mode="users", admin_password=PW, company_name="Deniz Gıda Ltd.",
    )  # fmt: skip
    return create_app(s, llm=get_llm("mock")), s


def web(app):
    return TestClient(app, follow_redirects=False)


def login(app, password=PW):
    c = web(app)
    r = c.post("/login", data={"username": "yonetici", "password": password})
    return c, r


def enable(app, s):
    """Yönetici girişi yapar ve doğrulamayı açar; (istemci, gizli anahtar, kurtarma kodları) döndürür."""
    c, r = login(app)
    assert r.status_code == 303
    c.post("/hesabim/2fa/baslat")
    with make_session_factory(s.database_url)[1]() as ses:
        secret = accounts.list_users(ses)[0].totp_secret
    r = c.post("/hesabim/2fa/ac", data={"kod": totp_now(secret)})
    assert r.status_code == 200 and "Kurtarma kodlarınız" in r.text
    codes = re.findall(r"<code>([0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4})</code>", r.text)
    return c, secret, codes


def test_totp_matches_rfc_6238_test_vector():
    secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # RFC 6238 ek B: "12345678901234567890" (SHA-1)
    assert accounts.totp_code(secret, 59 // 30) == "287082"  # 94287082'nin son 6 hanesi
    assert accounts.totp_code(secret, 1111111109 // 30) == "081804"
    assert accounts.match_totp(secret, "287082", now=59) == 1
    assert accounts.match_totp(secret, "287082", now=59 + 30) == 1  # bir adım payı
    assert accounts.match_totp(secret, "287082", now=59 + 120) is None  # fazla eski
    assert accounts.match_totp(secret, "287082", after_step=1, now=59) is None  # yeniden kullanım
    assert accounts.match_totp(secret, "12345", now=59) is None
    assert accounts.match_totp(secret, "abcdef", now=59) is None


def test_without_2fa_login_is_unchanged_and_attempts_are_logged(env):
    app, s = env
    c, r = login(app)
    assert r.status_code == 303 and "oturum" in r.headers["set-cookie"]
    assert login(app, "yanlis-sifre-123")[1].status_code == 401
    page = c.get("/hesabim").text
    assert "İki adımlı doğrulama" in page and "Etkinleştir" in page
    assert "Başarılı" in page and "Başarısız" in page and "Son giriş denemeleri" in page


def test_enabling_requires_a_correct_code_and_shows_recovery_codes_once(env):
    app, s = env
    c, _ = login(app)
    c.post("/hesabim/2fa/baslat")
    page = c.get("/hesabim").text
    assert "otpauth://totp/" in page and "anahtar girerek ekle" in page
    bad = c.post("/hesabim/2fa/ac", data={"kod": "000000"})
    assert bad.status_code == 303 and "Kod hatalı" in c.get(bad.headers["location"]).text
    with make_session_factory(s.database_url)[1]() as ses:
        user = accounts.list_users(ses)[0]
        assert not user.totp_enabled and user.totp_secret
        secret = user.totp_secret
    ok = c.post("/hesabim/2fa/ac", data={"kod": totp_now(secret)})
    assert "Kurtarma kodlarınız" in ok.text and ok.text.count("<code>") >= 10
    after = c.get("/hesabim").text
    assert "Kurtarma kodlarınız" not in after and "Kalan kurtarma kodu: 10" in after  # bir daha gösterilmez


def test_login_with_2fa_needs_the_code_and_no_session_before_it(env):
    app, s = env
    _, secret, _ = enable(app, s)
    c, r = login(app)
    assert r.status_code == 200 and "Doğrula ve giriş yap" in r.text
    assert "oturum" not in r.headers.get("set-cookie", "")
    assert c.get("/belgeler").status_code == 303  # şifre yetmez: oturum yok
    wrong = c.post("/login/dogrulama", data={"kod": "123456"})
    assert wrong.status_code == 401 and "Kod hatalı" in wrong.text
    good = c.post("/login/dogrulama", data={"kod": totp_now(secret, 1)})  # bir adım ilerideki kod da kabul
    assert good.status_code == 303 and "oturum" in good.headers["set-cookie"]
    assert c.get("/belgeler").status_code == 200


def test_a_code_cannot_be_used_twice(env):
    app, s = env
    _, secret, _ = enable(app, s)  # etkinleştirmede kullanılan adım artık yanmış
    c, _ = login(app)
    assert c.post("/login/dogrulama", data={"kod": totp_now(secret)}).status_code == 401
    code = totp_now(secret, 1)
    assert c.post("/login/dogrulama", data={"kod": code}).status_code == 303
    c2, _ = login(app)
    assert c2.post("/login/dogrulama", data={"kod": code}).status_code == 401  # aynı kod yeniden kullanılamaz


def test_second_step_without_password_step_or_with_forged_cookie_goes_back_to_login(env):
    app, s = env
    _, secret, _ = enable(app, s)
    c = web(app)
    assert c.post("/login/dogrulama", data={"kod": totp_now(secret, 1)}).headers["location"] == "/login"
    c.cookies.set("mfa", "1.9999999999.sahte")
    assert c.post("/login/dogrulama", data={"kod": totp_now(secret, 1)}).headers["location"] == "/login"


def test_pending_token_expires_and_dies_with_a_password_change(env):
    app, s = env
    with make_session_factory(s.database_url)[1]() as ses:
        user = accounts.list_users(ses)[0]
        tok = accounts.pending_token(user, now=1000)
        assert accounts.user_from_pending(ses, tok, now=1000 + 100) is user
        assert accounts.user_from_pending(ses, tok, now=1000 + accounts.MFA_PENDING_SECONDS + 1) is None
        accounts.set_password(ses, user, "Tamamen-yeni-sifre-77")
        assert accounts.user_from_pending(ses, tok, now=1000 + 100) is None


def test_recovery_code_works_once_and_is_reported(env):
    app, s = env
    _, secret, codes = enable(app, s)
    assert len(codes) == 10
    c, _ = login(app)
    r = c.post("/login/dogrulama", data={"kod": codes[0].upper()})
    assert r.status_code == 303 and "hesabim" in r.headers["location"]
    assert "Kalan kurtarma kodu: 9" in c.get("/hesabim").text
    c2, _ = login(app)
    assert c2.post("/login/dogrulama", data={"kod": codes[0]}).status_code == 401  # tek kullanımlık
    c3, _ = login(app)
    assert c3.post("/login/dogrulama", data={"kod": codes[1]}).status_code == 303


def test_disabling_needs_password_and_code_then_login_is_single_step(env):
    app, s = env
    c, secret, codes = enable(app, s)
    deny = c.post("/hesabim/2fa/kapat", data={"password": "yanlis-sifre-123", "kod": codes[0]})
    assert "kapatılmadı" in c.get(deny.headers["location"]).text
    deny = c.post("/hesabim/2fa/kapat", data={"password": PW, "kod": "000000"})
    assert "kapatılmadı" in c.get(deny.headers["location"]).text
    ok = c.post("/hesabim/2fa/kapat", data={"password": PW, "kod": codes[2]})
    assert "kapatıldı" in c.get(ok.headers["location"]).text
    assert login(app)[1].status_code == 303  # yeniden tek adım


def test_operator_command_turns_2fa_off_without_touching_the_password(env):
    app, s = env
    enable(app, s)
    assert login(app)[1].status_code == 200  # ikinci adım istiyor
    assert sifre_sifirla.disable_two_factor(s, None) == "yonetici"
    _, r = login(app)
    assert r.status_code == 303 and "oturum" in r.headers["set-cookie"]  # şifre aynı, doğrulama yok


def test_failed_second_step_is_logged_and_secrets_are_never_listed(env):
    app, s = env
    c, secret, codes = enable(app, s)
    c2, _ = login(app)
    c2.post("/login/dogrulama", data={"kod": "654321"})
    page = c.get("/hesabim").text
    assert "doğrulama kodu" in page and "Başarısız" in page
    assert secret not in page.replace(" ", "") and codes[0] not in page  # etkin hesapta anahtar gösterilmez
    with make_session_factory(s.database_url)[1]() as ses:
        assert codes[0] not in accounts.list_users(ses)[0].recovery_json  # yalnızca özet saklanır


def test_settings_hub_links_to_the_account_page(env):
    app, _ = env
    c, _ = login(app)
    hub = c.get("/ayarlar").text
    assert "/hesabim" in hub and "Hesabım ve güvenlik" in hub


def test_english_pages(env):
    app, s = env
    c, secret, _ = enable(app, s)
    c.cookies.set("dil", "en")
    page = c.get("/hesabim").text
    assert "Two-step verification" in page and "Turn verification off" in page and "İki adımlı" not in page
    c2, _ = login(app)
    c2.cookies.set("dil", "en")
    assert "Verify and sign in" in c2.post("/login/dogrulama", data={"kod": "000000"}).text


def test_setup_page_shows_a_qr_code_and_still_works_without_it(env, monkeypatch):
    from docproc import admin

    app, s = env
    c, _ = login(app)
    c.post("/hesabim/2fa/baslat")
    page = c.get("/hesabim").text
    assert "<svg" in page and "QR kod tara" in page and "anahtar girerek ekle" in page  # QR + elle giriş
    monkeypatch.setattr(admin, "segno", None)  # kütüphane yoksa yalnızca anahtar gösterilir
    plain = c.get("/hesabim").text
    assert "QR kod tara" not in plain and "anahtar girerek ekle" in plain


def test_qr_encodes_the_otpauth_uri():
    from docproc.admin import qr_svg

    uri = accounts.totp_uri("JBSWY3DPEHPK3PXP", "yonetici", "Deniz Gıda")
    svg = qr_svg(uri)
    assert (
        svg.startswith("<svg") and "<path" in svg and "JBSWY3DPEHPK3PXP" not in svg
    )  # çizim, düz metin değil
    assert uri.startswith(
        "otpauth://totp/Deniz%20G%C4%B1da%3Ayonetici?secret=JBSWY3DPEHPK3PXP&issuer=Deniz%20G%C4%B1da"
    )
