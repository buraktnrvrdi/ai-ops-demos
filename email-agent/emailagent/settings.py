from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class EmailSettings:
    api_token: str
    database_url: str
    draft_dir: Path

    @classmethod
    def from_env(cls) -> EmailSettings:
        return cls(
            api_token=os.environ.get("API_TOKEN", ""),
            database_url=os.environ.get("EMAIL_DATABASE_URL", "sqlite:///./data/email.db"),
            draft_dir=Path(os.environ.get("DRAFT_DIR", "./data/taslaklar")),
        )
