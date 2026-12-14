"""SQLAlchemy 2 modelleri. Varsayılan SQLite; her SQLAlchemy URL'si (ör. PostgreSQL) çalışır."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, ForeignKey, Text, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from shared.dburl import is_race_error, make_engine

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
    source: Mapped[str | None]  # text | vision | efatura (metin katmanı | görüntü | UBL-TR XML)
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
    company_id: Mapped[int | None] = mapped_column(index=True)  # eşleşen kayıtlı firma (satıcı)
    learn_key: Mapped[str | None]  # öğrenilen düzeltmeler için satıcı anahtarı (ilk çıkarımdan)
    # e-Fatura (XML) belgelerinde: {"ettn", "profile", "invoice_type", "vat_rates": [kalem başına %]}
    einvoice_json: Mapped[str | None] = mapped_column(Text)
    order_no: Mapped[str | None] = mapped_column(index=True)  # eşleşen satın alma siparişi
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
    order_line_id: Mapped[int | None] = mapped_column(index=True)  # eşleşen sipariş satırı

    document: Mapped[Document] = relationship(back_populates="items")


class PurchaseOrder(Base):
    """Satın alma siparişi (ERP'den Excel/CSV ile içe aktarılır). Gelen fatura bununla karşılaştırılır."""

    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_no: Mapped[str] = mapped_column(unique=True, index=True)
    order_date: Mapped[str | None]  # ISO 8601
    supplier_name: Mapped[str | None]
    supplier_tax_id: Mapped[str | None] = mapped_column(index=True)
    currency: Mapped[str] = mapped_column(default="TRY")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    lines: Mapped[list[OrderLine]] = relationship(
        back_populates="order", cascade="all, delete-orphan", order_by="OrderLine.position"
    )


class OrderLine(Base):
    __tablename__ = "order_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    position: Mapped[int]
    product_code: Mapped[str | None]
    description: Mapped[str]
    quantity: Mapped[float]
    unit: Mapped[str | None]
    unit_price: Mapped[float | None]

    order: Mapped[PurchaseOrder] = relationship(back_populates="lines")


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
    # İki adımlı doğrulama (TOTP, RFC 6238). Etkinleştirilene kadar ``totp_enabled`` yanlıştır.
    totp_secret: Mapped[str | None]
    totp_enabled: Mapped[bool] = mapped_column(default=False)
    totp_last_step: Mapped[int] = mapped_column(default=0)  # aynı kodun ikinci kez kullanılmasını önler
    recovery_json: Mapped[str] = mapped_column(Text, default="[]")  # kurtarma kodlarının yalnızca özetleri


class LoginEvent(Base):
    """Giriş denemesi kaydı (başarılı/başarısız). Şifre ve kod hiçbir zaman saklanmaz."""

    __tablename__ = "login_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    username: Mapped[str] = mapped_column(index=True)
    ip: Mapped[str]
    ok: Mapped[bool]
    detail: Mapped[str] = mapped_column(default="")  # ör. "şifre", "doğrulama kodu", "kurtarma kodu"


class CompanyProfile(Base):
    """Şirket profili (tek satır): paneldeki ad, imza ve yapay zekânın şirketi tanıması için."""

    __tablename__ = "company_profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    about: Mapped[str] = mapped_column(Text, default="")  # ne iş yapıyoruz (yapay zekâya bağlam)
    sender_name: Mapped[str] = mapped_column(default="")  # yanıt imzasındaki kişi
    sender_title: Mapped[str] = mapped_column(default="")
    sender_email: Mapped[str] = mapped_column(default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class UserSession(Base):
    """Oturum çerezinin sunucu tarafı kaydı. Çerezdeki değerin yalnızca özeti (sha256) saklanır."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PasswordReset(Base):
    """Tek kullanımlık şifre belirleme/sıfırlama bağlantısı. Bağlantıdaki değerin yalnızca özeti saklanır."""

    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Company(Base):
    """Kayıtlı firma (tedarikçi). Belgedeki satıcı adı/vergi no buna eşlenir."""

    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    tax_id: Mapped[str | None] = mapped_column(index=True)  # yalnızca rakam/harf, boşluksuz
    aliases_json: Mapped[str] = mapped_column(Text, default="[]")  # belgede görülen diğer yazımlar
    origin: Mapped[str] = mapped_column(default="manuel")  # manuel | ice_aktarma | onaydan
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LearnedRule(Base):
    """İnsan düzeltmesinden öğrenilen kural: bu satıcıda ``field`` alanı ``wrong`` gelirse ``right`` yap."""

    __tablename__ = "learned_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(index=True)  # satıcı anahtarı (bkz. companies.learn_key)
    field: Mapped[str]  # skaler alan adı veya items.<alt alan>; tarih için kind=swap_dm
    kind: Mapped[str] = mapped_column(default="value")  # value | swap_dm (gün/ay yer değiştirme)
    wrong: Mapped[str] = mapped_column(Text, default="")
    right: Mapped[str] = mapped_column(Text, default="")
    seen: Mapped[int] = mapped_column(default=1)  # insanın bu düzeltmeyi kaç kez yaptığı
    applied: Mapped[int] = mapped_column(default=0)  # otomatik uygulama sayısı
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class OutboxJob(Base):
    """Dışarıya gidecek bir mesaj (muhasebe aktarımı veya bildirim); yeniden denemeli kuyruk."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(index=True)  # export | notify
    channel: Mapped[str]  # webhook | telegram | slack | notify_webhook
    event: Mapped[str]  # document.approved | inceleme | hata | vade | acil | test
    document_id: Mapped[int | None] = mapped_column(index=True)
    dedupe_key: Mapped[str | None] = mapped_column(unique=True)  # aynı bildirim iki kez gitmesin
    payload: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(default="pending", index=True)  # pending | sent | failed
    attempts: Mapped[int] = mapped_column(default=0)
    next_try_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MailboxState(Base):
    """IMAP gelen kutusunda kalınan yer (UID) ve son durum (yeniden başlatınca e-posta tekrar işlenmez)."""

    __tablename__ = "mailbox_state"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(unique=True)  # kullanıcı@sunucu/klasör
    uidvalidity: Mapped[int] = mapped_column(default=0)
    last_uid: Mapped[int] = mapped_column(default=0)
    last_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    failures: Mapped[int] = mapped_column(default=0)  # üst üste başarısız tur
    fetched_total: Mapped[int] = mapped_column(default=0)


# Sonradan eklenen sütunlar: eski veritabanlarına açılışta eklenir (create_all var olan tabloyu değiştirmez).
_ADDED_COLUMNS = {
    "documents": {
        "company_id": "INTEGER",
        "learn_key": "VARCHAR",
        "einvoice_json": "TEXT",
        "order_no": "VARCHAR",
    },
    "line_items": {"order_line_id": "INTEGER"},
    "users": {
        "totp_secret": "VARCHAR",
        "totp_enabled": "BOOLEAN NOT NULL DEFAULT FALSE",
        "totp_last_step": "INTEGER NOT NULL DEFAULT 0",
        "recovery_json": "TEXT NOT NULL DEFAULT '[]'",
    },
}


def _add_missing_columns(engine: Engine) -> None:
    insp = inspect(engine)
    for table, cols in _ADDED_COLUMNS.items():
        if not insp.has_table(table):
            continue
        have = {c["name"] for c in insp.get_columns(table)}
        for name, sql_type in cols.items():
            if name not in have:
                with engine.begin() as conn:
                    try:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}"))
                    except DBAPIError as exc:  # iki süreç aynı anda eklemeye çalıştıysa
                        if not is_race_error(exc):
                            raise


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
