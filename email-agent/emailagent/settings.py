from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class EmailSettings:
    api_token: str
    database_url: str
    draft_dir: Path
    # Canlı demo sınırları (bkz. shared/limits.py)
    rate_limit_per_minute: int = 0
    login_failures_per_minute: int = 10
    trust_proxy: bool = False
    trust_proxy_hops: int = 1  # önümüzdeki güvenilir vekil sayısı (X-Forwarded-For sağdan okunur)

    @classmethod
    def from_env(cls) -> EmailSettings:
        return cls(
            api_token=os.environ.get("API_TOKEN", ""),
            database_url=os.environ.get("EMAIL_DATABASE_URL", "sqlite:///./data/email.db"),
            draft_dir=Path(os.environ.get("DRAFT_DIR", "./data/taslaklar")),
            rate_limit_per_minute=int(os.environ.get("RATE_LIMIT_PER_MINUTE", "0") or 0),
            login_failures_per_minute=int(os.environ.get("LOGIN_FAILURES_PER_MINUTE", "10") or 10),
            trust_proxy=os.environ.get("TRUST_PROXY", "0").lower() in ("1", "true", "yes"),
            trust_proxy_hops=int(os.environ.get("TRUST_PROXY_HOPS", "1") or 1),
        )
