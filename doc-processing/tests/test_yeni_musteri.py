"""Müşteri kurulum betiği (deploy/yeni_musteri.py): Docker ve ağ olmadan test edilir."""

import importlib.util
import re
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("yeni_musteri", ROOT / "deploy" / "yeni_musteri.py")
ym = importlib.util.module_from_spec(SPEC)
sys.modules["yeni_musteri"] = ym
SPEC.loader.exec_module(ym)

LLM_KEY = "AIzaSyTestAnahtari-1234567890"


@pytest.fixture
def box(tmp_path, monkeypatch):
    """Betiği geçici bir klasörde, gerçek şablonla çalıştırır; ağ ve ortam değişkenleri izole."""
    template = tmp_path / ".env.prod.example"
    template.write_text((ROOT / ".env.prod.example").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(ym, "ENV_FILE", tmp_path / ".env.prod")
    monkeypatch.setattr(ym, "TEMPLATE", template)
    monkeypatch.setattr(ym, "ROOT", tmp_path)
    monkeypatch.setattr(ym, "resolve", lambda domain: "203.0.113.7")
    for var in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "IMAP_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    return tmp_path


def env_of(box) -> dict[str, str]:
    lines = (box / ".env.prod").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if re.match(r"^[A-Z][A-Z0-9_]*=", line))


@pytest.mark.parametrize("value", ["deniz.seninalan.com", "PANEL.Musteri.COM", "a-b.example.com.tr"])
def test_valid_domains_are_accepted_and_lowercased(value):
    assert ym.check_domain(value) == value.lower()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "localhost",
        "https://deniz.example.com",
        "deniz.example.com/panel",
        "deniz.example.com:8000",
        "bos luk.com",
        "-a.com",
    ],
)
def test_invalid_domains_are_rejected(value):
    with pytest.raises(ym.SetupError):
        ym.check_domain(value)


@pytest.mark.parametrize("bad", ["iki kelime", "a#b", 'a"b', "a$b", "a'b", "a\\b", "a`b"])
def test_secrets_that_would_break_the_env_file_are_rejected(bad):
    with pytest.raises(ym.SetupError):
        ym.check_secret("X", bad)
    assert ym.check_secret("X", "  güvenli-değer_1  ") == "güvenli-değer_1"


def test_fill_template_keeps_comments_and_replaces_only_known_keys():
    out = ym.fill_template(
        "# yorum\nDOMAIN=panel.x.com   # açıklama\nOTHER=1\nAPI_TOKEN=\n", {"DOMAIN": "a.b.com", "NEW": "z"}
    )
    assert out == "# yorum\nDOMAIN=a.b.com\nOTHER=1\nAPI_TOKEN=\nNEW=z\n"


def test_secrets_are_random_alphanumeric_and_long_and_admin_account_is_left_to_the_customer():
    a = ym.build_values("d.example.com", "gemini", LLM_KEY)
    b = ym.build_values("d.example.com", "gemini", LLM_KEY)
    assert re.fullmatch(r"[0-9a-f]{48}", a["POSTGRES_PASSWORD"]) and re.fullmatch(
        r"[0-9a-f]{64}", a["API_TOKEN"]
    )
    assert a["POSTGRES_PASSWORD"] != b["POSTGRES_PASSWORD"] and a["API_TOKEN"] != b["API_TOKEN"]
    assert a["ADMIN_PASSWORD"] == "" and a["COMPANY_NAME"] == ""  # sihirbaz için boş
    assert a["LLM_PROVIDER"] == "gemini" and a["GEMINI_API_KEY"] == LLM_KEY


def test_mock_or_missing_llm_key_is_refused():
    with pytest.raises(ym.SetupError, match="mock"):
        ym.build_values("d.example.com", "gemini", "")
    with pytest.raises(ym.SetupError, match="Bilinmeyen"):
        ym.build_values("d.example.com", "mock", "x")


def test_imap_adds_sent_folder_learning_only_when_a_mailbox_is_given():
    plain = ym.build_values("d.example.com", "openai", "sk-x")
    assert "IMAP_HOST" not in plain and "IMAP_SENT_FOLDER" not in plain and plain["OPENAI_API_KEY"] == "sk-x"
    mail = ym.build_values(
        "d.example.com",
        "gemini",
        LLM_KEY,
        {"IMAP_HOST": "imap.gmail.com", "IMAP_USER": "a@b.com", "IMAP_PASSWORD": "pw"},
    )
    assert mail["IMAP_SENT_FOLDER"] == "auto" and mail["IMAP_PASSWORD"] == "pw"


def test_env_file_is_private_and_never_overwritten(tmp_path):
    path = tmp_path / ".env.prod"
    ym.write_env(path, "A=1\n")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with pytest.raises(ym.SetupError, match="üzerine yazılmaz"):
        ym.write_env(path, "A=2\n")
    assert path.read_text() == "A=1\n"


def test_main_writes_a_complete_env_without_printing_any_secret(box, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", LLM_KEY)
    assert ym.main(["--alan-adi", "Deniz.SeninAlan.com", "--etkilesimsiz"]) == 0
    out = capsys.readouterr()
    env = env_of(box)
    assert env["DOMAIN"] == "deniz.seninalan.com" and env["GEMINI_API_KEY"] == LLM_KEY
    assert env["POSTGRES_PASSWORD"] and env["API_TOKEN"] and env["ADMIN_PASSWORD"] == ""
    assert env["ADMIN_USERNAME"] == "yonetici" and env["BACKUP_AT"].startswith(
        "03:30"
    )  # şablon varsayılanları korundu
    for secret in (env["POSTGRES_PASSWORD"], env["API_TOKEN"], LLM_KEY):
        assert secret not in out.out and secret not in out.err
    assert "203.0.113.7" in out.out and "make prod-up" in out.out
    assert stat.S_IMODE((box / ".env.prod").stat().st_mode) == 0o600


def test_compose_required_variables_are_all_filled(box, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", LLM_KEY)
    ym.main(["--alan-adi", "d.example.com", "--etkilesimsiz"])
    env = env_of(box)
    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    for name in set(re.findall(r"\$\{(\w+):\?", compose)):
        assert env.get(name), f"{name} boş kaldı"


def test_second_run_refuses_and_keeps_the_first_file(box, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", LLM_KEY)
    ym.main(["--alan-adi", "d.example.com", "--etkilesimsiz"])
    first = (box / ".env.prod").read_text()
    assert ym.main(["--alan-adi", "baska.example.com", "--etkilesimsiz"]) == 1
    assert "üzerine yazılmaz" in capsys.readouterr().err and (box / ".env.prod").read_text() == first


def test_noninteractive_run_without_a_key_fails_instead_of_asking(box, capsys):
    assert ym.main(["--alan-adi", "d.example.com", "--etkilesimsiz"]) == 1
    assert "GEMINI_API_KEY gerekli" in capsys.readouterr().err and not (box / ".env.prod").exists()


def test_imap_password_comes_from_the_environment_not_the_command_line(box, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", LLM_KEY)
    monkeypatch.setenv("IMAP_PASSWORD", "uygulama-sifresi-abcd")
    ym.main(
        [
            "--alan-adi",
            "d.example.com",
            "--imap-host",
            "imap.gmail.com",
            "--imap-kullanici",
            "a@b.com",
            "--etkilesimsiz",
        ]
    )
    env = env_of(box)
    assert env["IMAP_HOST"] == "imap.gmail.com" and env["IMAP_PASSWORD"] == "uygulama-sifresi-abcd"
    assert env["IMAP_SENT_FOLDER"] == "auto"
    assert "--imap-sifre" not in " ".join(
        ym.build_values.__code__.co_varnames
    )  # komut satırında şifre bayrağı yok


def test_unresolvable_domain_gives_a_dns_hint_not_a_failure(box, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", LLM_KEY)
    monkeypatch.setattr(ym, "resolve", lambda d: None)
    assert ym.main(["--alan-adi", "d.example.com", "--etkilesimsiz"]) == 0
    assert "A kaydı" in capsys.readouterr().out


def test_setup_code_is_read_from_the_server_log_last_one_wins():
    log = "x\nKod:   AAAA-1111-BBBB\ny\n=== KURULUM KODU ===\nKod:   0123-4567-89AB\n"
    assert ym.extract_code(log) == "0123-4567-89AB" and ym.extract_code("kod yok") is None


def test_start_stack_waits_until_the_code_appears(box, monkeypatch):
    monkeypatch.setattr(ym.shutil, "which", lambda name: "/usr/bin/docker")
    calls = []
    logs = iter(["", "", "Kod:   AAAA-BBBB-CCCC"])

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "logs" in cmd:
            return SimpleNamespace(returncode=0, stdout=next(logs))
        return SimpleNamespace(returncode=0)

    code = ym.start_stack(fake_run, sleep=lambda s: None)
    assert code == "AAAA-BBBB-CCCC" and "up" in calls[0] and "--build" in calls[0]
    assert sum("logs" in c for c in calls) == 3


def test_start_stack_reports_missing_docker_and_failed_start(box, monkeypatch):
    monkeypatch.setattr(ym.shutil, "which", lambda name: None)
    with pytest.raises(ym.SetupError, match="Docker bulunamadı"):
        ym.start_stack(lambda *a, **k: None)
    monkeypatch.setattr(ym.shutil, "which", lambda name: "/usr/bin/docker")
    with pytest.raises(ym.SetupError, match="Başlatma başarısız"):
        ym.start_stack(lambda *a, **k: SimpleNamespace(returncode=1))


def test_baslat_prints_the_handover_block_with_url_and_code(box, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", LLM_KEY)
    monkeypatch.setattr(ym, "start_stack", lambda *a, **k: "AAAA-BBBB-CCCC")
    assert ym.main(["--alan-adi", "d.example.com", "--etkilesimsiz", "--baslat"]) == 0
    out = capsys.readouterr().out
    assert (
        "https://d.example.com/kurulum" in out
        and "AAAA-BBBB-CCCC" in out
        and "make prod-sifre-sifirla" in out
    )


# -- yerel model (ollama): anahtar gerekmez, veri sunucudan çıkmaz --------------------------------------------
def test_local_model_needs_no_key_and_turns_on_the_ollama_service(box, capsys):
    assert ym.main(["--alan-adi", "d.example.com", "--saglayici", "ollama", "--etkilesimsiz"]) == 0
    env = env_of(box)
    assert env["LLM_PROVIDER"] == "ollama" and env["COMPOSE_PROFILES"] == "yerel"
    assert env["LLM_MODEL"] == ym.LOCAL_MODEL and env["LLM_VISION_MODEL"] == ym.LOCAL_VISION_MODEL
    assert int(env["LLM_TIMEOUT"]) >= 300 and int(env["AI_TIMEOUT"]) > int(env["LLM_TIMEOUT"])
    assert not env.get("GEMINI_API_KEY") and not env.get("OPENAI_API_KEY")
    out = capsys.readouterr().out
    assert "yerel model" in out and "make prod-model-indir" in out


def test_model_name_can_be_chosen_and_is_validated(box):
    values = ym.build_values("d.example.com", "ollama", "", model="qwen2.5:14b")
    assert values["LLM_MODEL"] == "qwen2.5:14b" and ym.local_models(values) == [
        "qwen2.5:14b",
        ym.LOCAL_VISION_MODEL,
    ]
    assert ym.local_models(ym.build_values("d.example.com", "gemini", LLM_KEY)) == []
    with pytest.raises(ym.SetupError, match="model adı"):
        ym.build_values("d.example.com", "ollama", "", model="qwen; rm -rf /")


def test_start_stack_pulls_local_models_after_starting(box, monkeypatch):
    monkeypatch.setattr(ym.shutil, "which", lambda name: "/usr/bin/docker")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="Kod:   AAAA-BBBB-CCCC" if "logs" in cmd else "")

    assert ym.start_stack(fake_run, sleep=lambda s: None, models=["m1", "m2"]) == "AAAA-BBBB-CCCC"
    pulls = [c[-1] for c in calls if "pull" in c]
    assert "up" in calls[0] and pulls == ["m1", "m2"]
    with pytest.raises(ym.SetupError, match="Model indirilemedi: m1"):
        ym.start_stack(lambda cmd, **kw: SimpleNamespace(returncode=1 if "pull" in cmd else 0), models=["m1"])


def test_compose_starts_the_local_model_only_with_its_profile():
    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    block = compose.split("\n  ollama:", 1)[1].split("\n  restore:", 1)[0]
    assert 'profiles: ["yerel"]' in block and "ports:" not in block  # dışarı açılmaz
    assert "OLLAMA_BASE_URL: ${OLLAMA_BASE_URL:-http://ollama:11434/v1}" in compose
