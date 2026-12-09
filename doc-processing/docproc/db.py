"""SQLAlchemy 2 modelleri. Varsayılan SQLite; her SQLAlchemy URL'si (ör. PostgreSQL) çalışır."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, ForeignKey, Text, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

# Document.status değerleri
PENDING = "pending_review"
AUTO_APPROVED = "auto_approved"
APPROVED = "approved"
REJECTED = "rejected"
FAILED = "failed"
EXPORTABLE = (APPROVED, AUTO_APPROVED)


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str]
    stored_name: Mapped[str]
    status: Mapped[str] = mapped_column(index=True)
    source: Mapped[str | None]  # text | vision (metin katmanı | görüntü)
    provider: Mapped[str | None]
    source_ref: Mapped[str | None]  # ör. n8n'den geldiyse e-posta kimliği
    doc_type: Mapped[str | None]
    document_number: Mapped[str | None] = mapped_column(index=True)
    seller_name: Mapped[str | None]
    currency: Mapped[str | None]
    issue_date: Mapped[str | None]
    total_amount: Mapped[float | None]
    overall_confidence: Mapped[float | None]
    needs_review: Mapped[bool] = mapped_column(default=False)
    processing_seconds: Mapped[float | None]
    raw_json: Mapped[str | None] = mapped_column(Text)  # İnsan düzeltmeleri dahil Extraction
    validated_json: Mapped[str | None] = mapped_column(Text)  # ValidatedDocument (türetilmiş)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    items: Mapped[list[LineItemRow]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="LineItemRow.position"
    )


class LineItemRow(Base):
    __tablename__ = "line_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    position: Mapped[int]
    description: Mapped[str | None]
    hs_code: Mapped[str | None]
    quantity: Mapped[float | None]
    unit: Mapped[str | None]
    unit_price: Mapped[float | None]
    total: Mapped[float | None]

    document: Mapped[Document] = relationship(back_populates="items")


class AuditLog(Base):
    """Kim, neyi, ne zaman değiştirdi. Satırlar yalnızca eklenir, hiç değiştirilmez."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str]
    action: Mapped[str]  # ingested | field_edited | approved | rejected
    document_id: Mapped[int | None] = mapped_column(index=True)
    field: Mapped[str | None]
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)


class Feedback(Base):
    """Kullanıcıların panelden bıraktığı hata bildirimi, öneri veya soru."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str]
    kind: Mapped[str]  # hata | oneri | soru
    page: Mapped[str | None]
    message: Mapped[str] = mapped_column(Text)
    done: Mapped[bool] = mapped_column(default=False)


class User(Base):
    """Panel kullanıcısı (``AUTH_MODE=users``). Şifre scrypt ile özetlenir, düz metin saklanmaz."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True, index=True)
    password_hash: Mapped[str]
    role: Mapped[str]  # admin | reviewer | viewer
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UserSession(Base):
    """Oturum çerezinin sunucu tarafı kaydı. Çerezdeki değerin yalnızca özeti (sha256) saklanır."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _create_tables(engine: Engine) -> None:
    """Aynı anda başlayan iki süreç (panel ve örnek veri yükleyici) boş veritabanında yarışabilir:
    biri tabloyu yaratırken öteki "already exists" alır. Hatayı yutup bir kez daha denemek yeterlidir."""
    for attempt in range(3):
        try:
            Base.metadata.create_all(engine)
            return
        except OperationalError as exc:
            if "already exists" not in str(exc) or attempt == 2:
                raise
            time.sleep(0.2)


def make_session_factory(database_url: str) -> tuple[Engine, sessionmaker]:
    if database_url.startswith("sqlite:///") and ":memory:" not in database_url:
        Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    kwargs = {"connect_args": {"check_same_thread": False}} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, **kwargs)
    _create_tables(engine)
    return engine, sessionmaker(engine, expire_on_commit=False)
