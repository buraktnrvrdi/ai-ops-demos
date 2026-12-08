import json
from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient
from test_panel import FakeEmailClient

from docproc.app import create_app
from docproc.settings import Settings
from shared.limits import reset_budget
from shared.llm import get_llm

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture(autouse=True)
def clean_budget(monkeypatch):
    for k in ("LLM_DAILY_CALL_LIMIT", "LLM_DAILY_TOKEN_LIMIT", "LLM_BUDGET_FILE"):
        monkeypatch.delenv(k, raising=False)
    reset_budget()
    yield
    reset_budget()


@pytest.fixture
def pdf_bytes(corpus):
    out, docs = corpus
    return (out / "documents" / f"{docs[0].stem}.pdf").read_bytes()


def make(tmp_path, **kw):
    settings = Settings(f"sqlite:///{tmp_path / 'l.db'}", tmp_path / "up", TOKEN, **kw)
    return TestClient(create_app(settings, llm=get_llm("mock"), email_client=FakeEmailClient()))


def upload(client, pdf, headers_extra=None):
    headers = AUTH | (headers_extra or {})
    return client.post("/documents", files={"file": ("f.pdf", pdf, "application/pdf")}, headers=headers)


# -- hız sınırı -------------------------------------------------------------------------------------------------
def test_rate_limit_is_off_by_default(tmp_path, pdf_bytes):
    c = make(tmp_path)
    assert all(upload(c, pdf_bytes).status_code == 201 for _ in range(4))


def test_llm_upload_route_is_rate_limited_per_ip(tmp_path, pdf_bytes):
    c = make(tmp_path, rate_limit_per_minute=2)
    assert [upload(c, pdf_bytes).status_code for _ in range(2)] == [201, 201]
    r = upload(c, pdf_bytes)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert "dakikalık" in r.json()["detail"]


def test_read_only_and_non_llm_routes_are_not_rate_limited(tmp_path, pdf_bytes):
    c = make(tmp_path, rate_limit_per_minute=1)
    upload(c, pdf_bytes)
    assert all(c.get("/health").status_code == 200 for _ in range(5))
    assert all(c.get("/documents", headers=AUTH).status_code == 200 for _ in range(5))


def test_browser_requests_get_an_html_page_not_json(tmp_path, pdf_bytes):
    c = make(tmp_path, rate_limit_per_minute=1)
    assert upload(c, pdf_bytes).status_code == 201
    r = upload(c, pdf_bytes, headers_extra={"accept": "text/html"})
    assert r.status_code == 429 and "text/html" in r.headers["content-type"] and "Çok fazla istek" in r.text


def test_rate_limit_is_per_client_ip_behind_a_trusted_proxy(tmp_path, pdf_bytes):
    c = make(tmp_path, rate_limit_per_minute=1, trust_proxy=True)
    codes = [
        upload(c, pdf_bytes, {"x-forwarded-for": ip}).status_code for ip in ("1.1.1.1", "1.1.1.1", "2.2.2.2")
    ]
    assert codes == [201, 429, 201]  # aynı IP engellendi, başka IP etkilenmedi


def test_forwarded_header_is_ignored_without_trust_proxy(tmp_path, pdf_bytes):
    c = make(tmp_path, rate_limit_per_minute=1)  # trust_proxy kapalı: sahte başlık sınırı aşmaya yaramaz
    codes = [upload(c, pdf_bytes, {"x-forwarded-for": f"9.9.9.{i}"}).status_code for i in range(3)]
    assert codes == [201, 429, 429]


# -- kaba kuvvet koruması -----------------------------------------------------------------------------------------
def test_repeated_wrong_passwords_lock_the_ip_even_for_the_correct_one(tmp_path):
    c = make(tmp_path, login_failures_per_minute=3)
    assert [c.post("/login", data={"token": "yanlis"}).status_code for _ in range(3)] == [401, 401, 401]
    blocked = c.post("/login", data={"token": TOKEN})
    assert blocked.status_code == 429 and "hatalı giriş" in blocked.text
    assert c.get("/health").status_code == 429  # o IP'den hiçbir istek geçmez


def test_wrong_api_tokens_also_count_and_other_ips_are_unaffected(tmp_path):
    c = make(tmp_path, login_failures_per_minute=2, trust_proxy=True)
    bad = {"Authorization": "Bearer yanlis"}
    assert [
        c.get("/documents", headers=bad | {"x-forwarded-for": "5.5.5.5"}).status_code for _ in range(2)
    ] == [401, 401]
    assert c.get("/documents", headers=AUTH | {"x-forwarded-for": "5.5.5.5"}).status_code == 429
    assert c.get("/documents", headers=AUTH | {"x-forwarded-for": "6.6.6.6"}).status_code == 200


def test_successful_requests_do_not_count_as_failures(tmp_path):
    c = make(tmp_path, login_failures_per_minute=2)
    assert all(c.get("/documents", headers=AUTH).status_code == 200 for _ in range(10))
    assert c.post("/login", data={"token": TOKEN}, follow_redirects=False).status_code == 303


# -- günlük bütçe ----------------------------------------------------------------------------------------------------
def exhaust(monkeypatch, tmp_path, calls=1):
    path = tmp_path / "budget.json"
    monkeypatch.setenv("LLM_DAILY_CALL_LIMIT", str(calls))
    monkeypatch.setenv("LLM_BUDGET_FILE", str(path))
    reset_budget()
    from shared.limits import get_budget

    get_budget().add_calls(calls)
    return path


def test_upload_is_refused_with_429_before_any_document_is_created(tmp_path, monkeypatch, pdf_bytes):
    exhaust(monkeypatch, tmp_path)
    c = make(tmp_path)
    r = upload(c, pdf_bytes)
    assert r.status_code == 429 and "bütçesi doldu" in r.json()["detail"] and r.headers["Retry-After"]
    assert c.get("/stats", headers=AUTH).json()["total"] == 0  # belge/kayıt oluşmadı, LLM'e gidilmedi
    uploads = tmp_path / "up"
    assert not (uploads.exists() and list(uploads.glob("*.pdf")))  # dosya diske de yazılmadı


def test_ui_upload_redirects_with_a_message_and_creates_nothing(tmp_path, monkeypatch, pdf_bytes):
    exhaust(monkeypatch, tmp_path)
    c = make(tmp_path)
    c.cookies.set("api_token", TOKEN)
    r = c.post("/ui/upload", files={"file": ("f.pdf", pdf_bytes, "application/pdf")}, follow_redirects=False)
    location = unquote_plus(r.headers["location"])
    assert r.status_code == 303 and location.startswith("/belgeler?error=") and "bütçesi doldu" in location
    assert c.get("/stats", headers=AUTH).json()["total"] == 0


def test_budget_does_not_affect_mock_provider_or_unconfigured_runs(tmp_path, pdf_bytes):
    assert upload(make(tmp_path), pdf_bytes).status_code == 201  # bütçe ayarsız


def test_system_page_shows_budget_status_and_limits(tmp_path, monkeypatch):
    exhaust(monkeypatch, tmp_path, calls=3)
    c = make(tmp_path, rate_limit_per_minute=7, login_failures_per_minute=4)
    c.cookies.set("api_token", TOKEN)
    html = c.get("/sistem").text
    assert "Kullanım sınırları" in html and "<b>3</b> / 3" in html and "Bütçe doldu" in html
    assert "dakikada <b>7</b>" in html and "dakikada <b>4</b> deneme" in html


def test_system_page_explains_when_no_budget_is_configured(tmp_path):
    c = make(tmp_path)
    c.cookies.set("api_token", TOKEN)
    html = c.get("/sistem").text
    assert "Günlük bütçe ayarlı değil" in html and "kapalı" in html


def test_settings_read_limits_from_environment(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "12")
    monkeypatch.setenv("LOGIN_FAILURES_PER_MINUTE", "5")
    monkeypatch.setenv("TRUST_PROXY", "1")
    monkeypatch.setenv("API_TOKEN", "x")
    s = Settings.from_env()
    assert (s.rate_limit_per_minute, s.login_failures_per_minute, s.trust_proxy) == (12, 5, True)
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE")
    monkeypatch.delenv("TRUST_PROXY")
    assert Settings.from_env().rate_limit_per_minute == 0 and Settings.from_env().trust_proxy is False


def test_json_budget_file_is_valid_after_use(tmp_path, monkeypatch):
    path = exhaust(monkeypatch, tmp_path, calls=2)
    assert json.loads(path.read_text())["calls"] == 2


def test_spoofed_left_forwarded_for_cannot_bypass_the_rate_limit(tmp_path, pdf_bytes):
    c = make(tmp_path, rate_limit_per_minute=1, trust_proxy=True)
    codes = [upload(c, pdf_bytes, {"x-forwarded-for": f"9.9.9.{i}, 7.7.7.7"}).status_code for i in range(3)]
    assert codes == [201, 429, 429]  # vekilin eklediği 7.7.7.7 hep aynı: sahte soldaki değerler işe yaramaz
