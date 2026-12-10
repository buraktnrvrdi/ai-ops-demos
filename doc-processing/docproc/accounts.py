"""Kullanıcı hesapları, roller ve oturumlar (``AUTH_MODE=users``).

Yalnızca standart kütüphane: şifreler ``hashlib.scrypt`` ile tuzlanıp özetlenir, oturum çerezi rastgele bir
değerdir ve veritabanında yalnızca sha256 özeti tutulur (veritabanı sızsa bile çerez taklit edilemez).

Roller: ``admin`` (her şey + kullanıcı yönetimi + silme), ``reviewer`` (yükler, düzeltir, onaylar),
``viewer`` (yalnızca okur).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import PasswordReset, User, UserSession

ROLES = ("admin", "reviewer", "viewer")
ROLE_LABELS = {
    "admin": "Yönetici",
    "reviewer": "İnceleyici (düzeltir, onaylar)",
    "viewer": "İzleyici (salt okunur)",
}
MIN_PASSWORD = 10
_USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{2,39}$")
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
_DUMMY_HASH = ""  # kullanıcı yokken de aynı süreyi harcamak için (zamanlama farkından kullanıcı adı sızmasın)


class AccountError(ValueError):
    """Kullanıcıya gösterilebilecek (Türkçe) hesap hatası."""


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        candidate = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(digest) // 2
        )
        return hmac.compare_digest(candidate.hex(), digest)
    except (ValueError, TypeError):
        return False


def validate_username(username: str) -> str:
    name = (username or "").strip().lower()
    if not _USERNAME.match(name):
        raise AccountError(
            "Kullanıcı adı 3-40 karakter olmalı: küçük harf, rakam, nokta, tire veya alt çizgi."
        )
    return name


def validate_password(password: str, username: str = "") -> None:
    if len(password or "") < MIN_PASSWORD:
        raise AccountError(f"Şifre en az {MIN_PASSWORD} karakter olmalı.")
    if username and password.lower() == username.lower():
        raise AccountError("Şifre kullanıcı adıyla aynı olamaz.")
    if password.strip() != password:
        raise AccountError("Şifre boşlukla başlayıp bitemez.")


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def count_users(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(User)) or 0


def _active_admins(session: Session) -> int:
    return (
        session.scalar(select(func.count()).select_from(User).where(User.role == "admin", User.active)) or 0
    )


def create_user(session: Session, username: str, password: str, role: str) -> User:
    name = validate_username(username)
    if role not in ROLES:
        raise AccountError("Geçersiz rol.")
    validate_password(password, name)
    if session.scalar(select(User).where(User.username == name)):
        raise AccountError("Bu kullanıcı adı zaten kayıtlı.")
    user = User(username=name, password_hash=hash_password(password), role=role)
    session.add(user)
    session.commit()
    return user


def ensure_admin(session: Session, username: str, password: str | None) -> tuple[User, str | None] | None:
    """Hiç kullanıcı yoksa ilk yöneticiyi oluşturur. Şifre verilmediyse üretilir ve döndürülür."""
    if count_users(session):
        return None
    generated = None
    if not password:
        generated = password = secrets.token_urlsafe(12)
    return create_user(session, username, password, "admin"), generated


RESET_HOURS = 24


def create_reset(session: Session, user: User, hours: int = RESET_HOURS) -> str:
    """Tek kullanımlık şifre belirleme bağlantısı değerini döndürür (yalnızca özeti saklanır).

    Kullanıcının önceki açık bağlantıları iptal edilir: aynı anda tek geçerli bağlantı vardır."""
    for old in session.scalars(select(PasswordReset).where(PasswordReset.user_id == user.id)):
        session.delete(old)
    raw = secrets.token_urlsafe(32)
    session.add(
        PasswordReset(
            token_hash=_hash_token(raw), user_id=user.id, expires_at=_now() + timedelta(hours=hours)
        )
    )
    session.commit()
    return raw


def reset_target(session: Session, raw: str | None) -> User | None:
    """Bağlantı geçerliyse (var, süresi dolmamış, kullanıcı etkin) ilgili kullanıcı; değilse ``None``."""
    if not raw:
        return None
    row = session.scalar(select(PasswordReset).where(PasswordReset.token_hash == _hash_token(raw)))
    if row is None:
        return None
    if _as_utc(row.expires_at) < _now():
        session.delete(row)
        session.commit()
        return None
    user = session.get(User, row.user_id)
    return user if user and user.active else None


def consume_reset(session: Session, raw: str, new_password: str) -> User:
    """Yeni şifreyi belirler, bağlantıyı yakar ve eski oturumları kapatır."""
    user = reset_target(session, raw)
    if user is None:
        raise AccountError(
            "Bağlantı geçersiz ya da süresi dolmuş. Size bağlantıyı gönderen kişiden yenisini isteyin."
        )
    set_password(session, user, new_password)  # şifre kurallarını doğrular; hata verirse bağlantı yanmaz
    for row in session.scalars(select(PasswordReset).where(PasswordReset.user_id == user.id)):
        session.delete(row)
    session.commit()
    return user


def authenticate(session: Session, username: str, password: str) -> User | None:
    global _DUMMY_HASH
    if not _DUMMY_HASH:
        _DUMMY_HASH = hash_password("kullanici-yok-sahte-sifre")
    user = session.scalar(select(User).where(User.username == (username or "").strip().lower()))
    ok = verify_password(password or "", user.password_hash if user else _DUMMY_HASH)
    if not (user and ok and user.active):
        return None
    user.last_login_at = _now()
    session.commit()
    return user


def start_session(session: Session, user: User, hours: int) -> str:
    raw = secrets.token_urlsafe(32)
    session.add(
        UserSession(token_hash=_hash_token(raw), user_id=user.id, expires_at=_now() + timedelta(hours=hours))
    )
    session.commit()
    return raw


def user_for_session(session: Session, raw: str | None) -> User | None:
    if not raw:
        return None
    row = session.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(raw)))
    if row is None:
        return None
    if _as_utc(row.expires_at) < _now():
        session.delete(row)
        session.commit()
        return None
    user = session.get(User, row.user_id)
    return user if user and user.active else None


def end_session(session: Session, raw: str | None) -> None:
    if raw:
        for row in session.scalars(select(UserSession).where(UserSession.token_hash == _hash_token(raw))):
            session.delete(row)
        session.commit()


def end_user_sessions(session: Session, user_id: int) -> None:
    for row in session.scalars(select(UserSession).where(UserSession.user_id == user_id)):
        session.delete(row)
    session.commit()


def set_password(session: Session, user: User, new_password: str) -> None:
    validate_password(new_password, user.username)
    user.password_hash = hash_password(new_password)
    session.commit()
    end_user_sessions(session, user.id)  # şifre değişince eski oturumlar kapanır


def set_active(session: Session, user: User, active: bool) -> None:
    if not active and user.role == "admin" and user.active and _active_admins(session) <= 1:
        raise AccountError("Son etkin yönetici devre dışı bırakılamaz.")
    user.active = active
    session.commit()
    if not active:
        end_user_sessions(session, user.id)


def set_role(session: Session, user: User, role: str) -> None:
    if role not in ROLES:
        raise AccountError("Geçersiz rol.")
    if user.role == "admin" and role != "admin" and user.active and _active_admins(session) <= 1:
        raise AccountError("Son etkin yöneticinin rolü değiştirilemez.")
    user.role = role
    session.commit()


def list_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.username)))
