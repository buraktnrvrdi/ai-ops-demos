"""E-posta kayıtları için SQLAlchemy 2 modelleri (varsayılan SQLite, PostgreSQL uyumlu).

Gizlilik: e-posta gövdesi saklanmaz. Yalnızca konu, gönderen, analiz sonucu ve yanıt taslağı tutulur.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, ForeignKey, Text, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker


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
    has_attachments: Mapped[bool]
    provider: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    draft: Mapped[Draft | None] = relationship(back_populates="email", uselist=False)
    attachments: Mapped[list[AttachmentLink]] = relationship(back_populates="email")


class Draft(Base):
    """Yanıt taslağı. Sistem bunu asla göndermez; yalnızca kaydeder."""

    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    email_id: Mapped[int] = mapped_column(ForeignKey("email_log.id"), unique=True)
    body: Mapped[str] = mapped_column(Text)
    placeholders: Mapped[str]  # virgülle ayrılmış "[ONAY GEREKLİ: ...]" etiketleri
    eml_path: Mapped[str | None]
    status: Mapped[str] = mapped_column(default="taslak")  # taslak (gönderilmedi)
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


def make_session_factory(database_url: str) -> tuple[Engine, sessionmaker]:
    if database_url.startswith("sqlite:///") and ":memory:" not in database_url:
        Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    kwargs = {"connect_args": {"check_same_thread": False}} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, **kwargs)
    Base.metadata.create_all(engine)
    return engine, sessionmaker(engine, expire_on_commit=False)
