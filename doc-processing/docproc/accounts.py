"""Kullanıcı hesapları, roller ve oturumlar (``AUTH_MODE=users``).

Yalnızca standart kütüphane: şifreler ``hashlib.scrypt`` ile tuzlanıp özetlenir, oturum çerezi rastgele bir
değerdir ve veritabanında yalnızca sha256 özeti tutulur (veritabanı sızsa bile çerez taklit edilemez).

Roller: ``admin`` (her şey + kullanıcı yönetimi + silme), ``reviewer`` (yükler, düzeltir, onaylar),
``viewer`` (yalnızca okur).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import LoginEvent, PasswordReset, User, UserSession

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

# -- iki adımlı doğrulama (TOTP, RFC 6238: SHA-1, 6 hane, 30 sn; Google Authenticator ile uyumlu) --
TOTP_STEP = 30
TOTP_WINDOW = 1  # saat farkı payı: bir önceki/sonraki 30 sn'lik kod da kabul edilir
RECOVERY_CODES = 10
MFA_PENDING_SECONDS = 300


def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), "sha1").digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{value % 10**6:06d}"


def totp_uri(secret: str, account: str, issuer: str) -> str:
    label = quote(f"{issuer}:{account}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"


def match_totp(secret: str, code: str, after_step: int = 0, now: float | None = None) -> int | None:
    """Kod geçerliyse eşleşen adımı döndürür; ``after_step`` ve öncesi (yeniden kullanım) reddedilir."""
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(code) != 6:
        return None
    current = int((time.time() if now is None else now) // TOTP_STEP)
    found = None
    for step in range(current - TOTP_WINDOW, current + TOTP_WINDOW + 1):
        if hmac.compare_digest(totp_code(secret, step), code) and step > after_step:
            found = step
    return found


def _recovery_hash(code: str) -> str:
    return hashlib.sha256("".join(ch for ch in code.lower() if ch.isalnum()).encode()).hexdigest()


def new_recovery_codes() -> list[str]:
    return [
        f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(RECOVERY_CODES)
    ]


def begin_totp(session: Session, user: User) -> str:
    """Yeni bir gizli anahtar üretir (henüz etkin değil; kullanıcı ilk kodu doğrulayınca açılır)."""
    user.totp_secret = new_totp_secret()
    user.totp_enabled = False
    session.commit()
    return user.totp_secret


def enable_totp(session: Session, user: User, code: str) -> list[str]:
    """İlk kodu doğrular, doğrulamayı açar ve **bir kez gösterilecek** kurtarma kodlarını döndürür."""
    step = match_totp(user.totp_secret, code) if user.totp_secret else None
    if step is None:
        raise AccountError("Kod hatalı. Uygulamadaki güncel 6 haneli kodu yazın.")
    codes = new_recovery_codes()
    user.totp_enabled, user.totp_last_step = True, step
    user.recovery_json = json.dumps([_recovery_hash(c) for c in codes])
    session.commit()
    return codes


def disable_totp(session: Session, user: User) -> None:
    user.totp_secret, user.totp_enabled, user.totp_last_step, user.recovery_json = None, False, 0, "[]"
    session.commit()


def check_second_factor(session: Session, user: User, code: str) -> str | None:
    """Kod geçerliyse hangisi olduğunu ("kod" | "kurtarma"), değilse ``None`` döndürür."""
    if not (user.totp_enabled and user.totp_secret):
        return None
    step = match_totp(user.totp_secret, code, user.totp_last_step)
    if step is not None:
        user.totp_last_step = step
        session.commit()
        return "kod"
    hashes = json.loads(user.recovery_json or "[]")
    digest = _recovery_hash(code or "")
    if digest in hashes:
        hashes.remove(digest)  # kurtarma kodu tek kullanımlıktır
        user.recovery_json = json.dumps(hashes)
        session.commit()
        return "kurtarma"
    return None


def recovery_left(user: User) -> int:
    return len(json.loads(user.recovery_json or "[]"))


def pending_token(user: User, now: float | None = None) -> str:
    """Şifre doğrulandı, ikinci adım bekleniyor: 5 dk geçerli, kullanıcıya bağlı, imzalı (DB'siz) belirteç.

    İmza anahtarı kullanıcının şifre özetidir: şifre değişince eski belirteçler ölür."""
    exp = int(time.time() if now is None else now) + MFA_PENDING_SECONDS
    msg = f"{user.id}.{exp}"
    return f"{msg}.{hmac.new(user.password_hash.encode(), msg.encode(), 'sha256').hexdigest()}"


def user_from_pending(session: Session, token: str | None, now: float | None = None) -> User | None:
    try:
        uid, exp, sig = (token or "").split(".")
        user = session.get(User, int(uid))
        if user is None or not user.active or int(exp) < (time.time() if now is None else now):
            return None
        good = hmac.new(user.password_hash.encode(), f"{uid}.{exp}".encode(), "sha256").hexdigest()
        return user if hmac.compare_digest(good, sig) else None
    except ValueError:
        return None


def record_login(session: Session, username: str, ip: str, ok: bool, detail: str = "") -> None:
    session.add(LoginEvent(username=(username or "")[:80].lower(), ip=ip[:60], ok=ok, detail=detail[:60]))
    session.commit()


def recent_logins(session: Session, username: str, limit: int = 15) -> list[LoginEvent]:
    stmt = select(LoginEvent).where(LoginEvent.username == username.lower()).order_by(LoginEvent.id.desc())
    return list(session.scalars(stmt.limit(limit)))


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
