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
    team_enabled: bool = (
        False  # True: menüde "Kullanıcılar" (ekip/rol yönetimi); varsayılan tek kullanıcılı kurulum
    )
    default_lang: str = "tr"  # tarayıcı dili yoksa ve çerez seçilmemişse: "tr" | "en"
    company_name: str = ""  # boşsa ilk kurulumda girilen şirket adı kullanılır (demo kipinde örnek şirket)
    brand_note: str | None = None  # None: yalnızca demo kipinde "demo (sentetik veri)"
    admin_username: str = "yonetici"  # AUTH_MODE=users iken ilk yönetici
    admin_password: str = ""  # boşsa rastgele üretilir ve açılışta bir kez yazdırılır
    cookie_secure: str = "auto"  # auto | 1 | 0
    retention_days: int = 0  # 0 = kapalı; python -m docproc.retention bu süreden eski kayıtları siler
    trust_proxy_hops: int = 1  # önümüzdeki güvenilir vekil sayısı (X-Forwarded-For sağdan okunur)
    # -- gerçek kullanım özellikleri (hepsi varsayılan kapalı; bkz. docs/OZELLIKLER.md) --------------
    doc_types_file: str = ""  # ek belge türleri (TOML); boşsa yalnızca yerleşik üç tür
    watch_dir: str = ""  # bu klasöre bırakılan PDF/ZIP'ler arka planda işlenir
    watch_interval_seconds: int = 30
    export_webhook_url: str = ""  # onaylanan belgeler JSON olarak buraya POST edilir (muhasebe/ERP)
    export_webhook_secret: str = ""  # imza: X-Docproc-Signature: sha256=HMAC(gövde)
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    slack_webhook_url: str = ""
    notify_webhook_url: str = ""  # genel JSON bildirimi ({"text": ..., "event": ...})
    notify_events: str = "inceleme,hata,vade,acil"
    notify_daily_at: str = "08:30"  # vade özeti saati (Türkiye saati)
    notify_due_days: int = 7
    public_base_url: str = ""  # bildirimlerdeki bağlantılar için (ör. https://panel.firma.com)
    learning_enabled: bool = True  # insan düzeltmelerinden firma bazlı kural öğrenme
    learn_min_count: int = 2  # bir düzeltme kaç kez görülünce otomatik uygulanır
    require_known_supplier: bool = False  # kayıtlı olmayan satıcıdan gelen belge incelemeye düşer
    price_alert_pct: float = (
        10.0  # aynı üründe son faturaya göre bu yüzdeden fazla artış incelemeye düşer (0 = kapalı)
    )
    worker_enabled: bool = True  # arka plan işçisi (klasör, aktarım kuyruğu, bildirimler)
    # -- gerçek gelen kutusu (IMAP, salt okunur) ------------------------------------------------------
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_password: str = ""
    imap_ssl: bool = True
    imap_folder: str = "INBOX"
    imap_poll_seconds: int = 120
    imap_since_days: int = 7  # ilk bağlanışta ve UIDVALIDITY değişince kaç gün geriye bakılır
    imap_max_per_poll: int = 25
    imap_sent_folder: str = ""  # "" = kapalı; "auto" = Gönderilmiş klasörünü bul; ya da klasör adı
    imap_sent_since_days: int = 90  # kullanıcının üslubunu öğrenmek için geriye bakılacak gün
    imap_sent_max_per_poll: int = 50
    imap_ignore_senders: str = ""  # virgülle: bu adresler/alan adları atlanır (ör. @firmam.com)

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
            company_name=(env("COMPANY_NAME", "") or "").strip(),
            brand_note=env("BRAND_NOTE") if env("BRAND_NOTE") is not None else None,
            # Gerçek kullanımda varsayılan: kullanıcı hesapları (ilk açılışta kurulum sihirbazı).
            auth_mode=(
                env("AUTH_MODE")
                or ("token" if env("DEMO_MODE", "0").lower() in ("1", "true", "yes") else "users")
            ).lower(),
            session_hours=int(env("SESSION_HOURS", "12") or 12),
            team_enabled=env("TEAM_ENABLED", "0").lower() in ("1", "true", "yes"),
            admin_username=env("ADMIN_USERNAME", "yonetici") or "yonetici",
            admin_password=env("ADMIN_PASSWORD", ""),
            cookie_secure=env("COOKIE_SECURE", "auto").lower(),
            retention_days=int(env("RETENTION_DAYS", "0") or 0),
            demo_mode=env("DEMO_MODE", "0").lower() in ("1", "true", "yes"),
            demo_password_hint=env("DEMO_PASSWORD_HINT", ""),
            demo_max_upload_total_mb=int(env("DEMO_MAX_UPLOAD_TOTAL_MB", "200") or 200),
            doc_types_file=env("DOC_TYPES_FILE", "") or "",
            watch_dir=env("WATCH_DIR", "") or "",
            watch_interval_seconds=max(5, int(env("WATCH_INTERVAL_SECONDS", "30") or 30)),
            export_webhook_url=env("EXPORT_WEBHOOK_URL", "") or "",
            export_webhook_secret=env("EXPORT_WEBHOOK_SECRET", "") or "",
            telegram_bot_token=env("TELEGRAM_BOT_TOKEN", "") or "",
            telegram_chat_id=env("TELEGRAM_CHAT_ID", "") or "",
            slack_webhook_url=env("SLACK_WEBHOOK_URL", "") or "",
            notify_webhook_url=env("NOTIFY_WEBHOOK_URL", "") or "",
            notify_events=env("NOTIFY_EVENTS") or cls.notify_events,
            notify_daily_at=env("NOTIFY_DAILY_AT", cls.notify_daily_at) or cls.notify_daily_at,
            notify_due_days=int(env("NOTIFY_DUE_DAYS", "7") or 7),
            public_base_url=(env("PUBLIC_BASE_URL", "") or "").rstrip("/"),
            learning_enabled=(env("LEARNING_ENABLED") or "1").lower() in ("1", "true", "yes"),
            learn_min_count=max(1, int(env("LEARN_MIN_COUNT", "2") or 2)),
            require_known_supplier=env("REQUIRE_KNOWN_SUPPLIER", "0").lower() in ("1", "true", "yes"),
            price_alert_pct=float(env("PRICE_ALERT_PCT", str(cls.price_alert_pct))),
            worker_enabled=(env("WORKER_ENABLED") or "1").lower() in ("1", "true", "yes"),
            imap_host=(env("IMAP_HOST", "") or "").strip(),
            imap_port=int(env("IMAP_PORT", "") or 993),
            imap_user=(env("IMAP_USER", "") or "").strip(),
            imap_password=env("IMAP_PASSWORD", "") or "",
            imap_ssl=(env("IMAP_SSL") or "1").lower() in ("1", "true", "yes"),
            imap_folder=(env("IMAP_FOLDER", "") or "INBOX").strip(),
            imap_poll_seconds=max(30, int(env("IMAP_POLL_SECONDS", "") or 120)),
            imap_since_days=max(1, int(env("IMAP_SINCE_DAYS", "") or 7)),
            imap_max_per_poll=max(1, int(env("IMAP_MAX_PER_POLL", "") or 25)),
            imap_sent_folder=(env("IMAP_SENT_FOLDER", "") or "").strip(),
            imap_sent_since_days=max(1, int(env("IMAP_SENT_SINCE_DAYS", "") or 90)),
            imap_sent_max_per_poll=max(1, int(env("IMAP_SENT_MAX_PER_POLL", "") or 50)),
            imap_ignore_senders=env("IMAP_IGNORE_SENDERS", "") or "",
        )
