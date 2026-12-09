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
    demo_mode: bool = False  # herkese açık demo: örnek veri doğrudan yüklenir, Mailpit/n8n yok
    demo_password_hint: str = ""  # giriş ekranında gösterilen ipucu (demo şifresi herkese açıktır)
    demo_max_upload_total_mb: int = 200  # demo modunda yüklenen PDF'lerin toplam sınırı
    trust_proxy: bool = False
    auth_mode: str = "token"  # token: tek paylaşımlı şifre (demo) | users: kullanıcı hesapları ve roller
    session_hours: int = 12
    default_lang: str = "tr"  # tarayıcı dili yoksa ve çerez seçilmemişse: "tr" | "en"
    company_name: str = "Marmara Gıda İthalat A.Ş."  # sayfa başlığı ve üst bant
    brand_note: str | None = None  # None: demo/token kipinde "demo (sentetik veri)", kullanıcı kipinde boş
    admin_username: str = "yonetici"  # AUTH_MODE=users iken ilk yönetici
    admin_password: str = ""  # boşsa rastgele üretilir ve açılışta bir kez yazdırılır
    cookie_secure: str = "auto"  # auto | 1 | 0
    retention_days: int = 0  # 0 = kapalı; python -m docproc.retention bu süreden eski kayıtları siler
    trust_proxy_hops: int = 1  # önümüzdeki güvenilir vekil sayısı (X-Forwarded-For sağdan okunur)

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
            trust_proxy_hops=int(env("TRUST_PROXY_HOPS", "1") or 1),
            default_lang=(env("DEFAULT_LANG", "tr") or "tr").lower(),
            company_name=env("COMPANY_NAME", "Marmara Gıda İthalat A.Ş.") or "Marmara Gıda İthalat A.Ş.",
            brand_note=env("BRAND_NOTE") if env("BRAND_NOTE") is not None else None,
            auth_mode=env("AUTH_MODE", "token").lower(),
            session_hours=int(env("SESSION_HOURS", "12") or 12),
            admin_username=env("ADMIN_USERNAME", "yonetici") or "yonetici",
            admin_password=env("ADMIN_PASSWORD", ""),
            cookie_secure=env("COOKIE_SECURE", "auto").lower(),
            retention_days=int(env("RETENTION_DAYS", "0") or 0),
            demo_mode=env("DEMO_MODE", "0").lower() in ("1", "true", "yes"),
            demo_password_hint=env("DEMO_PASSWORD_HINT", ""),
            demo_max_upload_total_mb=int(env("DEMO_MAX_UPLOAD_TOTAL_MB", "200") or 200),
        )
