"""Veritabanı adresi ve motor ayarları: SQLite (varsayılan) ve PostgreSQL (üretim) için ortak yardımcılar."""

from __future__ import annotations

from sqlalchemy.engine import Engine, create_engine
from sqlalchemy.exc import DBAPIError


def normalize_url(url: str) -> str:
    """``postgres://`` ve ``postgresql://`` (sağlayıcıların verdiği biçim) psycopg 3 sürücüsüne çevrilir."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def make_engine(url: str) -> Engine:
    url = normalize_url(url)
    if is_sqlite(url):
        return create_engine(url, connect_args={"check_same_thread": False})
    # pool_pre_ping: replace stale connections after a DB restart; pool_recycle: long-idle ones.
    return create_engine(url, pool_pre_ping=True, pool_recycle=1800)


def is_race_error(exc: DBAPIError) -> bool:
    """İki süreç aynı anda tablo/sütun yaratırsa ikincisi "zaten var" hatası alır (SQLite ve PostgreSQL)."""
    text = str(exc).lower()
    return any(
        s in text for s in ("already exists", "duplicate column", "duplicate_column", "duplicate_table")
    )
