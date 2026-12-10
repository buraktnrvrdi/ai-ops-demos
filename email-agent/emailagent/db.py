"""E-posta kayıtları için SQLAlchemy 2 modelleri (varsayılan SQLite, PostgreSQL uyumlu).

Gizlilik: e-posta gövdesi saklanmaz. Yalnızca konu, gönderen, analiz sonucu ve yanıt taslağı tutulur.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, ForeignKey, Text, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from shared.dburl import is_race_error, make_engine


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class EmailLog(Base):
    __tablename__ = "email_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(unique=True, index=True)
    mailpit_id: Mapped[str | None]
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    sender_name: Mapped[str]
    sender_address: Mapped[str | None]  # yanıt taslağının alıcısı için gerekli
    subject: Mapped[str]
    category: Mapped[str] = mapped_column(index=True)
    secondary_category: Mapped[str | None]
    confidence: Mapped[float]
    priority: Mapped[str]
    language: Mapped[str]
    summary: Mapped[str] = mapped_column(Text)
    suggested_action: Mapped[str] = mapped_column(Text)
    needs_human: Mapped[bool]
    needs_human_reasons: Mapped[str]  # virgülle ayrılmış
    entities_json: Mapped[str] = mapped_column(Text)
    pii_masked_json: Mapped[str] = mapped_column(Text)
    # Taslağın dayandığı politika parçaları: [{"id", "title", "text"}] (şirket politikası, kişisel veri değil)
    sources_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    # LLM kullanımı: {"model","input_tokens","output_tokens","seconds","calls","measured","cost_usd"}
    usage_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    has_attachments: Mapped[bool]
    reply_from: Mapped[str | None]  # taslağın "From" başlığı (şirket profilinden); boşsa varsayılan
    style_owner: Mapped[str | None]  # taslağı hangi hesabın üslubuyla yazmak gerektiği (bilinmiyorsa boş)
    style_applied: Mapped[bool] = mapped_column(
        default=False, server_default="0"
    )  # taslak kullanıcı üslubuyla yazıldı
    provider: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    draft: Mapped[Draft | None] = relationship(back_populates="email", uselist=False)
    attachments: Mapped[list[AttachmentLink]] = relationship(back_populates="email")


class StyleSample(Base):
    """Bir kullanıcının gönderdiği yanıtın *biçim* özellikleri (hitap, kapanış, imza). Gövde saklanmaz."""

    __tablename__ = "style_samples"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(index=True)  # yanıtı yazan hesap (posta kutusu adresi)
    message_id: Mapped[str] = mapped_column(unique=True)
    recipient_address: Mapped[str] = mapped_column(index=True)
    recipient_name: Mapped[str | None]
    greeting: Mapped[str | None]
    closing: Mapped[str | None]
    signature: Mapped[str | None]
    words: Mapped[int]
    language: Mapped[str]
    formal: Mapped[bool | None]
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StyleSetting(Base):
    """Kullanıcının üslup ayarı: öğrenme açık/kapalı ve elle yazılmış (öğrenileni ezen) hitap/kapanış/imza."""

    __tablename__ = "style_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(unique=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    greeting_override: Mapped[str | None]
    closing_override: Mapped[str | None]
    signature_override: Mapped[str | None]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class KnowledgeItem(Base):
    """Şirketin bilgi tabanı maddesi (politika, koşul, SSS); taslaklar fiyat/süre/koşulu buradan alır."""

    __tablename__ = "knowledge_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str]
    body: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Draft(Base):
    """Yanıt taslağı. Sistem bunu asla göndermez; yalnızca kaydeder."""

    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("email_log.id"), unique=True)
    body: Mapped[str] = mapped_column(Text)
    placeholders: Mapped[str]  # virgülle ayrılmış "[ONAY GEREKLİ: ...]" etiketleri
    eml_path: Mapped[str | None]
    status: Mapped[str] = mapped_column(default="taslak")  # taslak (gönderilmedi)
    edited: Mapped[bool] = mapped_column(default=False, server_default="0")  # insan metni değiştirdi
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    email: Mapped[EmailLog] = relationship(back_populates="draft")


class AttachmentLink(Base):
    """E-posta ekinin Proje 1'de (doc-processing) işlenmesinin sonucu."""

    __tablename__ = "attachment_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("email_log.id"), index=True)
    filename: Mapped[str]
    document_id: Mapped[int | None]
    document_status: Mapped[str | None]
    needs_review: Mapped[bool | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    email: Mapped[EmailLog] = relationship(back_populates="attachments")


class ErrorLog(Base):
    """n8n hata akışından gelen kayıtlar."""

    __tablename__ = "error_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    workflow: Mapped[str]
    node: Mapped[str | None]
    message: Mapped[str] = mapped_column(Text)


def _create_tables(engine: Engine) -> None:
    """Aynı anda başlayan iki süreç (panel ve örnek veri yükleyici) boş veritabanında yarışabilir:
    biri tabloyu yaratırken öteki "already exists" alır. Hatayı yutup bir kez daha denemek yeterlidir."""
    for attempt in range(3):
        try:
            Base.metadata.create_all(engine)
            return
        except DBAPIError as exc:
            if not is_race_error(exc) or attempt == 2:
                raise
            time.sleep(0.2)


def make_session_factory(database_url: str) -> tuple[Engine, sessionmaker]:
    if database_url.startswith("sqlite:///") and ":memory:" not in database_url:
        Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    engine = make_engine(database_url)
    _create_tables(engine)
    _add_missing_columns(engine)
    return engine, sessionmaker(engine, expire_on_commit=False)


# create_all var olan tablolara sütun eklemez; bu sürümde eklenen sütunlar için hafif, geri alınabilir geçiş.
_ADDED_COLUMNS = {
    "email_log": [
        ("sources_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("usage_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("style_applied", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("style_owner", "VARCHAR"),
        ("reply_from", "VARCHAR"),
    ],
    "drafts": [("edited", "BOOLEAN NOT NULL DEFAULT FALSE")],
}


def _add_missing_columns(engine: Engine) -> None:
    insp = inspect(engine)
    for table, columns in _ADDED_COLUMNS.items():
        have = {c["name"] for c in insp.get_columns(table)}
        with engine.begin() as conn:
            for name, ddl in columns:
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
