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

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.environ.get("DATABASE_URL", "sqlite:///./data/app.db"),
            upload_dir=Path(os.environ.get("UPLOAD_DIR", "./data/uploads")),
            api_token=os.environ.get("API_TOKEN", ""),
        )
