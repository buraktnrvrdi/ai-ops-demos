from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class Settings:
    database_url: str
    upload_dir: Path
    api_token: str
    # Tek panel için diğer servislerin adresleri. Docker'da servis adları, yerelde localhost.
    email_agent_url: str = "http://localhost:8001"
    mailpit_api_url: str = "http://localhost:8025"
    mailpit_smtp_host: str = "localhost"
    mailpit_smtp_port: int = 1025
    n8n_health_url: str = "http://localhost:5678/healthz"
    # Tarayıcıda açılacak bağlantılar (geliştirici araçları)
    public_mailpit_url: str = "http://localhost:8025"
    public_n8n_url: str = "http://localhost:5678"
    # Canlı demo sınırları (bkz. shared/limits.py): hız sınırı varsayılan kapalı, giriş koruması açık.
    rate_limit_per_minute: int = 0
    login_failures_per_minute: int = 10
    trust_proxy: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ.get
        return cls(
            database_url=env("DATABASE_URL", "sqlite:///./data/app.db"),
            upload_dir=Path(env("UPLOAD_DIR", "./data/uploads")),
            api_token=env("API_TOKEN", ""),
            email_agent_url=env("EMAIL_AGENT_URL", cls.email_agent_url),
            mailpit_api_url=env("MAILPIT_API_URL", cls.mailpit_api_url),
            mailpit_smtp_host=env("MAILPIT_SMTP_HOST", cls.mailpit_smtp_host),
            mailpit_smtp_port=int(env("MAILPIT_SMTP_PORT", str(cls.mailpit_smtp_port))),
            n8n_health_url=env("N8N_HEALTH_URL", cls.n8n_health_url),
            public_mailpit_url=env("PUBLIC_MAILPIT_URL", cls.public_mailpit_url),
            public_n8n_url=env("PUBLIC_N8N_URL", cls.public_n8n_url),
            rate_limit_per_minute=int(env("RATE_LIMIT_PER_MINUTE", "0") or 0),
            login_failures_per_minute=int(env("LOGIN_FAILURES_PER_MINUTE", "10") or 10),
            trust_proxy=env("TRUST_PROXY", "0").lower() in ("1", "true", "yes"),
        )
