import json
import threading
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from shared import limits
from shared.limits import BudgetedLLM, DailyBudget, SlidingWindowLimiter, client_ip, get_budget, reset_budget
from shared.llm import GeminiClient, LLMBudgetExceeded, LLMError, get_llm
from shared.usage import record


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# -- kaydıran pencereli hız sınırı -----------------------------------------------------------------
def test_limiter_allows_up_to_limit_then_blocks_and_recovers():
    clock = Clock()
    lim = SlidingWindowLimiter(3, 60, clock=clock)
    assert [lim.allow("a") for _ in range(4)] == [True, True, True, False]
    assert 0 < lim.retry_after("a") <= 60
    clock.t += 61
    assert lim.allow("a") and lim.retry_after("a") == 0.0


def test_limiter_window_slides_instead_of_resetting():
    clock = Clock()
    lim = SlidingWindowLimiter(2, 60, clock=clock)
    lim.allow("a")
    clock.t += 40
    lim.allow("a")
    clock.t += 30  # ilk olay düştü (70 sn önce), ikincisi hâlâ pencerede
    assert lim.allow("a") and not lim.allow("a")


def test_limiter_keys_are_independent_and_zero_limit_means_unlimited():
    lim = SlidingWindowLimiter(1, 60, clock=Clock())
    assert lim.allow("a") and not lim.allow("a") and lim.allow("b")
    assert all(SlidingWindowLimiter(0).allow("x") for _ in range(100))


def test_hit_and_blocked_do_not_consume_each_other():
    lim = SlidingWindowLimiter(2, 60, clock=Clock())
    assert not lim.blocked("ip")
    lim.hit("ip")
    assert not lim.blocked("ip")
    lim.hit("ip")
    assert lim.blocked("ip") and not lim.blocked("başka")


def test_limiter_memory_is_bounded():
    lim = SlidingWindowLimiter(1, 60, clock=Clock(), max_keys=50)
    for i in range(500):
        lim.allow(f"ip{i}")
    assert len(lim._events) <= 51


def test_client_ip_only_trusts_forwarded_header_when_told_to():
    req = SimpleNamespace(
        headers={"x-forwarded-for": "9.9.9.9, 10.0.0.1"}, client=SimpleNamespace(host="1.2.3.4")
    )
    assert client_ip(req) == "1.2.3.4"  # varsayılan: sahtelenebilir başlığa güvenme
    assert client_ip(req, trust_proxy=True) == "10.0.0.1"  # sağdan 1: önümüzdeki vekilin eklediği değer
    assert client_ip(req, trust_proxy=True, hops=2) == "9.9.9.9"  # iki vekil: sağdan 2.
    assert client_ip(req, trust_proxy=True, hops=5) == "9.9.9.9"  # hop sayısı listeden büyükse en soldaki
    assert client_ip(SimpleNamespace(headers={"x-forwarded-for": "8.8.8.8"}, client=None), True) == "8.8.8.8"
    assert client_ip(SimpleNamespace(headers={}, client=None)) == "bilinmiyor"


# -- günlük bütçe ----------------------------------------------------------------------------------
def test_budget_call_limit_blocks_with_turkish_reason():
    b = DailyBudget(max_calls=2)
    b.check()
    b.add_calls(2)
    with pytest.raises(LLMBudgetExceeded, match="çağrı sınırı"):
        b.check()
    assert b.status()["dolu"] and b.status()["cagri"] == 2


def test_budget_token_limit_and_usage_listener():
    b = DailyBudget(max_tokens=100)
    b.on_usage(60, 30, 0.1)
    b.check()
    b.on_usage(None, None, 0.1)  # token bildirmeyen sağlayıcı bütçeyi tüketmez
    assert b.status()["token"] == 90
    b.on_usage(10, 5, 0.1)
    with pytest.raises(LLMBudgetExceeded, match="token"):
        b.check()


def test_budget_resets_on_a_new_day_and_unlimited_never_blocks():
    day = {"d": "2026-11-30"}
    b = DailyBudget(max_calls=1, today=lambda: day["d"])
    b.add_calls(1)
    assert b.exceeded()
    day["d"] = "2026-12-01"
    assert b.exceeded() is None and b.status()["cagri"] == 0
    free = DailyBudget()
    free.add_calls(10**6)
    assert free.exceeded() is None and not free.enabled


def test_budget_persists_in_file_and_survives_a_restart(tmp_path):
    path = tmp_path / "b.json"
    DailyBudget(max_calls=5, path=path).add_calls(3)
    assert DailyBudget(max_calls=5, path=path).status()["cagri"] == 3
    assert json.loads(path.read_text())["calls"] == 3


def test_budget_file_recovers_from_corruption(tmp_path):
    path = tmp_path / "b.json"
    path.write_text("{bozuk json")
    b = DailyBudget(max_calls=5, path=path)
    b.add_calls(1)
    assert b.status()["cagri"] == 1


def test_budget_counts_are_exact_under_concurrency(tmp_path):
    b = DailyBudget(max_calls=10**6, path=tmp_path / "b.json")
    threads = [threading.Thread(target=lambda: [b.add_calls(1) for _ in range(25)]) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert b.status()["cagri"] == 200


def test_two_budget_objects_on_one_file_share_state(tmp_path):
    a, c = (
        DailyBudget(max_calls=3, path=tmp_path / "b.json"),
        DailyBudget(max_calls=3, path=tmp_path / "b.json"),
    )
    a.add_calls(2)
    c.add_calls(1)  # başka bir servis (süreç) gibi: aynı dosyayı paylaşır
    assert a.exceeded() and c.exceeded()


# -- sarmalayıcı: bütçe dolunca LLM'e hiç gidilmez -------------------------------------------------
class Out(BaseModel):
    ok: bool = True


class SpyLLM:
    name = "spy"
    model = "spy-1"

    def __init__(self):
        self.calls = 0

    def complete(self, *, system, user, schema, images=None):
        self.calls += 1
        return Out()


def test_budgeted_llm_counts_calls_and_refuses_without_calling_the_provider():
    inner, budget = SpyLLM(), DailyBudget(max_calls=2)
    llm = BudgetedLLM(inner, budget)
    assert (llm.name, llm.model) == ("spy", "spy-1")
    llm.complete(system="s", user="u", schema=Out)
    llm.complete(system="s", user="u", schema=Out)
    with pytest.raises(LLMBudgetExceeded):
        llm.complete(system="s", user="u", schema=Out)
    assert inner.calls == 2  # üçüncü çağrıda sağlayıcıya HİÇ gidilmedi (kota/para harcanmadı)


def test_budget_exceeded_is_an_llm_error_so_existing_handlers_catch_it():
    assert issubclass(LLMBudgetExceeded, LLMError)


# -- ortamdan kurulum ve get_llm sarmalaması -------------------------------------------------------
@pytest.fixture
def clean_budget(monkeypatch):
    for k in ("LLM_DAILY_CALL_LIMIT", "LLM_DAILY_TOKEN_LIMIT", "LLM_BUDGET_FILE"):
        monkeypatch.delenv(k, raising=False)
    reset_budget()
    yield
    reset_budget()


def test_no_limits_configured_means_no_budget_and_no_wrapping(clean_budget, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert get_budget() is None
    assert isinstance(get_llm("gemini"), GeminiClient)


def test_budget_is_built_from_env_and_wraps_real_providers_only(clean_budget, monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_DAILY_CALL_LIMIT", "5")
    monkeypatch.setenv("LLM_BUDGET_FILE", str(tmp_path / "b.json"))
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert isinstance(get_llm("gemini"), BudgetedLLM)
    assert get_llm("mock").name == "mock" and not isinstance(get_llm("mock"), BudgetedLLM)  # mock ücretsiz


def test_invalid_env_values_are_ignored(clean_budget, monkeypatch):
    monkeypatch.setenv("LLM_DAILY_CALL_LIMIT", "abc")
    monkeypatch.setenv("LLM_DAILY_TOKEN_LIMIT", "-5")
    assert get_budget() is None


def test_provider_token_usage_reaches_the_budget_through_the_listener(clean_budget, monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_DAILY_TOKEN_LIMIT", "1000")
    monkeypatch.setenv("LLM_BUDGET_FILE", str(tmp_path / "b.json"))
    budget = get_budget()
    record(300, 100, 0.2)  # sağlayıcı istemcilerinin yaptığı bildirim
    assert budget.status()["token"] == 400
    reset_budget()
    record(300, 100, 0.2)  # dinleyici kaldırıldı: eski bütçe artık sayılmaz
    assert json.loads((tmp_path / "b.json").read_text())["tokens"] == 400


def test_module_exposes_expected_names():
    assert {"DailyBudget", "BudgetedLLM", "SlidingWindowLimiter", "get_budget"} <= set(dir(limits))


def test_client_cannot_dodge_limits_by_spoofing_the_left_of_forwarded_for():
    """İstemci başlığa sahte IP yazsa da vekil gerçek IP'yi sona ekler; sınırlayıcı onu görür."""
    sahte = [
        SimpleNamespace(
            headers={"x-forwarded-for": f"6.6.6.{i}, 7.7.7.7"}, client=SimpleNamespace(host="10.1.1.1")
        )
        for i in range(5)
    ]
    assert {client_ip(r, trust_proxy=True) for r in sahte} == {"7.7.7.7"}
