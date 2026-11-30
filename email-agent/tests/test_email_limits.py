import pytest
from fastapi.testclient import TestClient

from emailagent.app import create_app
from emailagent.settings import EmailSettings
from shared.limits import get_budget, reset_budget
from shared.llm import get_llm

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MAIL = {"subject": "Teklif", "body": "Merhaba, fiyat listesi rica ederiz.", "sender": "Ali <ali@x.example>"}


@pytest.fixture(autouse=True)
def clean_budget(monkeypatch):
    for k in ("LLM_DAILY_CALL_LIMIT", "LLM_DAILY_TOKEN_LIMIT", "LLM_BUDGET_FILE"):
        monkeypatch.delenv(k, raising=False)
    reset_budget()
    yield
    reset_budget()


def make(tmp_path, **kw):
    settings = EmailSettings(TOKEN, f"sqlite:///{tmp_path / 'e.db'}", tmp_path / "taslak", **kw)
    return TestClient(create_app(llm=get_llm("mock"), settings=settings))


def process(c, n, **extra):
    body = MAIL | {"message_id": f"m{n}@x", **extra}
    return c.post("/emails/process", json=body, headers=AUTH)


def test_defaults_do_not_limit_the_n8n_flow(tmp_path):
    c = make(tmp_path)
    assert all(process(c, i).status_code == 200 for i in range(6))  # her dakika çalışan n8n akışı etkilenmez


def test_analyze_and_process_are_rate_limited_when_configured(tmp_path):
    c = make(tmp_path, rate_limit_per_minute=2)
    assert [process(c, i).status_code for i in range(3)] == [200, 200, 429]
    assert c.post("/analyze", json=MAIL, headers=AUTH).status_code == 429  # aynı IP, aynı pencere
    assert c.get("/health").status_code == 200 and c.get("/emails", headers=AUTH).status_code == 200


def test_wrong_tokens_lock_the_ip(tmp_path):
    c = make(tmp_path, login_failures_per_minute=2)
    bad = {"Authorization": "Bearer yanlis"}
    assert [c.get("/emails", headers=bad).status_code for _ in range(2)] == [401, 401]
    assert c.get("/emails", headers=AUTH).status_code == 429


def test_exhausted_budget_returns_429_before_any_llm_work(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_DAILY_CALL_LIMIT", "1")
    monkeypatch.setenv("LLM_BUDGET_FILE", str(tmp_path / "budget.json"))
    reset_budget()
    get_budget().add_calls(1)
    c = make(tmp_path)
    r = process(c, 1)
    assert r.status_code == 429 and "bütçesi doldu" in r.json()["detail"]
    assert c.post("/analyze", json=MAIL, headers=AUTH).status_code == 429
    assert c.get("/emails", headers=AUTH).json() == []  # hiçbir şey kaydedilmedi


def test_health_reports_budget_status_only_when_configured(tmp_path, monkeypatch):
    assert make(tmp_path).get("/health").json()["budget"] is None
    monkeypatch.setenv("LLM_DAILY_TOKEN_LIMIT", "500")
    monkeypatch.setenv("LLM_BUDGET_FILE", str(tmp_path / "budget.json"))
    reset_budget()
    b = make(tmp_path).get("/health").json()["budget"]
    assert b["token_siniri"] == 500 and b["token"] == 0 and b["dolu"] is False


def test_settings_read_limits_from_environment(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "9")
    monkeypatch.setenv("LOGIN_FAILURES_PER_MINUTE", "4")
    monkeypatch.setenv("TRUST_PROXY", "true")
    s = EmailSettings.from_env()
    assert (s.rate_limit_per_minute, s.login_failures_per_minute, s.trust_proxy) == (9, 4, True)
