"""Herkese açık canlı demo: demo modu, doğrudan örnek veri yükleme, açılış betiği."""

import re
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docproc import integrations, panel, seed_demo
from docproc.app import create_app
from docproc.db import Document, make_session_factory
from docproc.localagent import InProcessEmailAgent
from docproc.settings import Settings
from emailagent.settings import EmailSettings
from shared.llm import get_llm

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "demo"


@pytest.fixture
def env(tmp_path):
    """Demo modunda panel + süreç içi e-posta ajanı (hepsi geçici dizinde)."""
    settings = Settings(
        f"sqlite:///{tmp_path / 'panel.db'}",
        tmp_path / "uploads",
        TOKEN,
        demo_mode=True,
        demo_password_hint="demo",
    )
    agent = InProcessEmailAgent(
        EmailSettings(TOKEN, f"sqlite:///{tmp_path / 'email.db'}", tmp_path / "drafts"), get_llm("mock")
    )
    return settings, agent


@pytest.fixture
def client(env, monkeypatch):
    settings, agent = env

    def no_network(*args, **kwargs):  # Mailpit/n8n'e hiç gidilmemeli
        raise AssertionError("demo modunda dış servise istek atıldı")

    monkeypatch.setattr(integrations, "_request", no_network)
    monkeypatch.setattr(panel, "mailpit_info", no_network)
    monkeypatch.setattr(panel, "n8n_ok", no_network)
    # panel e-posta verisini e-posta servisinin API'sinden okur; testte aynı ajana yönlendirilir
    api = _agent_api(agent)
    c = TestClient(create_app(settings, llm=get_llm("mock"), email_client=api, sample_agent=agent))
    c.post("/login", data={"token": TOKEN})
    return c


class _agent_api:
    """Panelin okuduğu e-posta uçlarını süreç içi ajandan karşılayan minimal taklit."""

    def __init__(self, agent):
        self._a = agent

    def health(self):
        return self._a.health()

    def stats(self):
        from emailagent import service
        from emailagent.db import EmailLog  # noqa: F401

        with self._a._sessions() as s:
            return service.stats(s)

    def emails(self, **filters):
        from emailagent import service

        with self._a._sessions() as s:
            rows = service.recent_emails(s, limit=200)
            return [service.email_row(e) for e in rows]


def test_demo_banner_and_login_hint_only_in_demo_mode(tmp_path, env):
    settings, agent = env
    app = TestClient(create_app(settings, llm=get_llm("mock"), email_client=_agent_api(agent)))
    login = app.get("/login").text
    assert "Demo şifresi" in login and "<code>demo</code>" in login
    assert ".env" not in login  # ziyaretçinin erişemeyeceği kurulum ayrıntısı gösterilmez
    app.post("/login", data={"token": TOKEN})
    assert (
        "Herkese açık demo" in app.get("/").text
        and "gerçek belge veya kişisel veri yüklemeyin" in app.get("/").text
    )

    normal = Settings(f"sqlite:///{tmp_path / 'n.db'}", tmp_path / "u2", "gizli-sifre")
    plain = TestClient(create_app(normal, llm=get_llm("mock"), email_client=_agent_api(agent)))
    html = plain.get("/login").text
    assert "Demo şifresi" not in html and "varsayılan şifre" not in html
    assert "<code>.env</code>" in html  # yerel kurulumda şifrenin nerede olduğu söylenir
    plain.post("/login", data={"token": "gizli-sifre"})
    assert "Herkese açık demo" not in plain.get("/").text


def test_default_local_password_hint_is_still_shown(tmp_path, env):
    _, agent = env
    s = Settings(f"sqlite:///{tmp_path / 'd.db'}", tmp_path / "u3", "change-me")
    html = TestClient(create_app(s, llm=get_llm("mock"), email_client=_agent_api(agent))).get("/login").text
    assert "varsayılan şifre" in html and "<code>change-me</code>" in html


def test_system_page_in_demo_mode_hides_mailpit_and_n8n(client):
    html = client.get("/sistem").text
    assert "bu demoda kapalı" in html and "Mailpit ve n8n" in html
    assert "Anında" in html and "onsubmit" not in html
    assert "localhost:8025" not in html and "localhost:5678" not in html


def test_seed_button_loads_all_sample_emails_directly_and_is_idempotent(client, env):
    settings, agent = env
    r = client.post("/sistem/ornek-epostalar", follow_redirects=False)
    assert r.status_code == 303
    with agent._sessions() as s:
        from emailagent import service

        assert service.stats(s)["toplam"] == 60
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        docs = s.query(Document).all()
    assert len(docs) == 4 and all((d.source_ref or "").startswith("email:") for d in docs)
    again = client.post("/sistem/ornek-epostalar", follow_redirects=True)
    assert "zaten yüklü" in again.text
    with sf() as s:
        assert s.query(Document).count() == 4  # ikinci basış belge eklemez


def test_seeded_emails_are_visible_with_attachment_links(client):
    client.post("/sistem/ornek-epostalar")
    html = client.get("/eposta").text
    assert "Packing list for shipment" in html and "📎" in html


def test_upload_is_refused_when_demo_storage_is_full(tmp_path, env):
    settings, agent = env
    small = Settings(
        settings.database_url, settings.upload_dir, TOKEN, demo_mode=True, demo_max_upload_total_mb=1
    )
    c = TestClient(create_app(small, llm=get_llm("mock"), email_client=_agent_api(agent)))
    c.post("/login", data={"token": TOKEN})
    small.upload_dir.mkdir(parents=True, exist_ok=True)
    (small.upload_dir / "dolu.pdf").write_bytes(b"%PDF-" + b"0" * (1024 * 1024 + 10))
    pdf = next((ROOT / "sample-data" / "documents").glob("*.pdf")).read_bytes()
    r = c.post("/documents", headers={"Authorization": f"Bearer {TOKEN}"}, files={"file": ("a.pdf", pdf)})
    assert r.status_code == 507 and "Demo depolama sınırı" in r.text


def test_storage_limit_is_not_applied_outside_demo_mode(tmp_path, env):
    _, agent = env
    s = Settings(f"sqlite:///{tmp_path / 'x.db'}", tmp_path / "u9", TOKEN, demo_max_upload_total_mb=0)
    c = TestClient(create_app(s, llm=get_llm("mock"), email_client=_agent_api(agent)))
    pdf = next((ROOT / "sample-data" / "documents").glob("*.pdf")).read_bytes()
    r = c.post("/documents", headers={"Authorization": f"Bearer {TOKEN}"}, files={"file": ("a.pdf", pdf)})
    assert r.status_code == 201


def test_seed_demo_run_loads_documents_and_emails_and_is_safe_to_repeat(env):
    settings, agent = env
    first = seed_demo.run(settings, agent, get_llm("mock"))
    assert first == (30, 60)
    assert seed_demo.run(settings, agent, get_llm("mock")) == (0, 0)  # ikinci çalıştırma hiçbir şey eklemez
    sf = make_session_factory(settings.database_url)[1]
    with sf() as s:
        assert s.query(Document).count() == 34  # 30 örnek + 4 e-posta eki


def test_seed_demo_always_uses_mock_provider(monkeypatch, env):
    settings, agent = env
    seen = []
    monkeypatch.setattr(seed_demo, "get_llm", lambda name=None, *a, **k: seen.append(name) or get_llm("mock"))
    monkeypatch.setattr(seed_demo.Settings, "from_env", classmethod(lambda cls: settings))
    monkeypatch.setattr(seed_demo, "InProcessEmailAgent", lambda llm=None: agent)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")  # ortam gerçek sağlayıcıyı seçse bile
    assert seed_demo.main() == 0
    assert seen == ["mock"]


def test_start_script_is_valid_bash_and_exposes_only_the_panel():
    script = ROOT / "deploy" / "start.sh"
    assert subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode == 0
    text = script.read_text(encoding="utf-8")
    assert re.search(r"emailagent.app:create_app.*--host 127\.0\.0\.1", text)  # e-posta servisi yalnızca iç
    assert re.search(r'docproc.app:create_app.*--host 0\.0\.0\.0 --port "\$PORT"', text)
    assert "API_TOKEN:?" in text and "wait -n" in text


def test_start_script_refuses_to_run_without_token():
    r = subprocess.run(
        ["bash", str(ROOT / "deploy" / "start.sh")],
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert r.returncode != 0 and "API_TOKEN" in r.stderr


def test_image_ships_sample_data_but_not_ground_truth():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    assert 'CMD ["bash", "deploy/start.sh"]' in dockerfile
    assert "COPY sample-data/documents" in dockerfile and "emails.json" in dockerfile
    assert "ground_truth" not in dockerfile and "sample-data/emails/ground_truth.json" in ignore
    assert (ROOT / "sample-data" / "emails" / "emails.json").exists()


def test_system_page_shows_which_address_the_limiter_sees(env):
    settings, agent = env
    behind_proxy = Settings(
        settings.database_url,
        settings.upload_dir,
        TOKEN,
        demo_mode=True,
        trust_proxy=True,
        trust_proxy_hops=1,
    )
    c = TestClient(create_app(behind_proxy, llm=get_llm("mock"), email_client=_agent_api(agent)))
    c.post("/login", data={"token": TOKEN})
    html = c.get("/sistem", headers={"x-forwarded-for": "6.6.6.6, 203.0.113.9"}).text
    assert "<code>203.0.113.9</code>" in html and "6.6.6.6" not in html
