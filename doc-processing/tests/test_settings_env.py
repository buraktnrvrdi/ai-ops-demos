"""Boş bırakılmış ortam değişkenleri (docker compose ``${VAR:-}``) varsayılanı bozmamalı."""

from docproc.settings import Settings


def test_empty_env_values_keep_defaults(monkeypatch):
    for name in ("NOTIFY_EVENTS", "LEARNING_ENABLED", "WORKER_ENABLED", "NOTIFY_DAILY_AT", "LEARN_MIN_COUNT",
                 "WATCH_INTERVAL_SECONDS", "NOTIFY_DUE_DAYS"):  # fmt: skip
        monkeypatch.setenv(name, "")
    s = Settings.from_env()
    assert s.learning_enabled and s.worker_enabled
    assert s.notify_events == "inceleme,hata,vade,acil" and s.notify_daily_at == "08:30"
    assert (s.learn_min_count, s.watch_interval_seconds, s.notify_due_days) == (2, 30, 7)


def test_features_default_to_off(monkeypatch):
    for name in (
        "WATCH_DIR",
        "EXPORT_WEBHOOK_URL",
        "TELEGRAM_BOT_TOKEN",
        "SLACK_WEBHOOK_URL",
        "DOC_TYPES_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    s = Settings.from_env()
    assert not (
        s.watch_dir or s.export_webhook_url or s.telegram_bot_token or s.slack_webhook_url or s.doc_types_file
    )
    assert s.require_known_supplier is False
