"""Üretim kurulum dosyalarının tutarlılığı (Docker gerektirmez)."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROD = ROOT / "deploy" / "prod"


@pytest.mark.skipif(shutil.which("sh") is None, reason="sh yok")
@pytest.mark.parametrize("script", ["backup.sh", "restore.sh", "postgres-init.sh"])
def test_shell_scripts_have_valid_syntax(script):
    assert subprocess.run(["sh", "-n", str(PROD / script)], capture_output=True).returncode == 0


def test_compose_required_variables_are_documented_in_env_example():
    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    example = (ROOT / ".env.prod.example").read_text(encoding="utf-8")
    required = set(re.findall(r"\$\{(\w+):\?", compose))
    assert {"DOMAIN", "POSTGRES_PASSWORD"} <= required
    for name in required:
        assert re.search(rf"^{name}=", example, re.MULTILINE), f"{name} .env.prod.example içinde yok"


def test_prod_stack_exposes_only_the_proxy_and_hides_secrets():
    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    ports = re.findall(r'^\s+- "(\d+):', compose, re.MULTILINE)
    assert sorted(set(ports)) == ["443", "80"]  # veritabanı, panel ve e-posta servisi dışarı açılmaz
    assert "AUTH_MODE: users" in compose and 'COOKIE_SECURE: "1"' in compose  # paylaşımlı demo şifresi yok
    assert (
        ".env.prod" in (ROOT / ".gitignore").read_text() and "backups/" in (ROOT / ".gitignore").read_text()
    )
    assert re.search(r"^POSTGRES_PASSWORD=\s*(#.*)?$", (ROOT / ".env.prod.example").read_text(), re.MULTILINE)


def test_every_service_has_a_healthcheck_except_the_proxy_and_restore():
    compose = (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8")
    services = re.split(r"^services:\n", compose, flags=re.MULTILINE)[1].split("\nvolumes:\n")[0]
    for name, body in re.findall(r"^  (\w[\w-]*):\n((?:    .*\n|\n)+)", services, re.MULTILINE):
        if name not in ("caddy", "restore"):
            assert "healthcheck:" in body, f"{name} için healthcheck yok"


def test_caddy_proxies_only_the_panel():
    caddy = (PROD / "Caddyfile").read_text(encoding="utf-8")
    assert caddy.count("reverse_proxy") == 1 and "doc-processing:8000" in caddy
    assert "Strict-Transport-Security" in caddy
