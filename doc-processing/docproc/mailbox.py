# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Gerçek gelen kutusu (IMAP): yeni e-postalar kendiliğinden analiz edilir, PDF ekleri belge olur.

Güvenlik ve davranış ilkeleri:

* **Yalnızca okur.** Klasör ``readonly`` seçilir, içerik ``BODY.PEEK`` ile alınır: e-postalar okundu
  olarak işaretlenmez, taşınmaz, silinmez. Sistem hiçbir e-posta göndermez (SMTP kodu yoktur).
* **Kaldığı yeri hatırlar.** Her posta kutusu için son işlenen UID veritabanında tutulur
  (``mailbox_state``); uygulama yeniden başlasa da aynı e-posta iki kez işlenmez. UIDVALIDITY değişirse
  (kutu yeniden oluşturulmuşsa) son ``IMAP_SINCE_DAYS`` günden yeniden başlanır; e-posta ajanı ayrıca
  Message-ID ile mükerreri atlar.
* **İlk bağlanışta geçmişi yüklemez.** Yalnızca son ``IMAP_SINCE_DAYS`` (varsayılan 7) günün e-postaları
  alınır; eski gelen kutusu LLM bütçesini tüketmesin.
* **Şifre hiçbir yerde gösterilmez veya kaydedilmez** (ortam değişkeninden okunur, günlüğe yazılmaz).
* Hata olursa o tur durur, kaldığı UID'den sonraki turda devam eder; hata panelde görünür.
"""

from __future__ import annotations

import base64
import imaplib
import logging
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parseaddr

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import mailflow
from .db import MailboxState
from .integrations import ServiceUnavailable
from .mailimport import MAX_EML_BYTES, ParsedMail, parse_eml

log = logging.getLogger("docproc.mailbox")

CONNECT_TIMEOUT = 20
MAX_ERROR_LEN = 300
_SIZE_RE = re.compile(rb"UID (\d+)")
_SIZE_VAL_RE = re.compile(rb"RFC822\.SIZE (\d+)")


class MailboxError(RuntimeError):
    """Posta kutusuna bağlanılamadı veya yanıt beklenmedikti (mesaj kullanıcıya gösterilebilir; şifre içermez)."""


@dataclass(frozen=True)
class MailboxConfig:
    host: str = ""
    port: int = 993
    user: str = ""
    password: str = ""
    ssl: bool = True
    folder: str = "INBOX"
    poll_seconds: int = 120
    since_days: int = 7
    max_per_poll: int = 25
    sent_folder: str = ""
    sent_since_days: int = 90
    sent_max_per_poll: int = 50
    ignore_senders: tuple[str, ...] = ()

    @property
    def configured(self) -> bool:
        return bool(self.host and self.user and self.password)

    @property
    def key(self) -> str:
        return f"{self.user}@{self.host}/{self.folder}"[:300]

    @property
    def sent_key(self) -> str:
        return f"{self.user}@{self.host}/{self.sent_folder}|gonderilmis"[:300]

    @classmethod
    def from_settings(cls, s) -> MailboxConfig:
        return cls(
            host=s.imap_host, port=s.imap_port, user=s.imap_user, password=s.imap_password, ssl=s.imap_ssl,
            folder=s.imap_folder or "INBOX", poll_seconds=s.imap_poll_seconds, since_days=s.imap_since_days,
            max_per_poll=s.imap_max_per_poll, sent_folder=s.imap_sent_folder,
            sent_since_days=s.imap_sent_since_days, sent_max_per_poll=s.imap_sent_max_per_poll,
            ignore_senders=tuple(x.strip().lower() for x in s.imap_ignore_senders.split(",") if x.strip()),
        )  # fmt: skip


def _short(exc: BaseException) -> str:
    """Kullanıcıya gösterilecek kısa hata; sunucunun ham yanıtı (şifre/ayrıntı sızdırabilir) atılır."""
    if isinstance(exc, imaplib.IMAP4.error):
        text = str(exc)
        if "AUTHENTICATIONFAILED" in text.upper() or "LOGIN" in text.upper() or "credentials" in text.lower():
            return (
                "Giriş reddedildi: kullanıcı adı veya (uygulama) şifresi yanlış, ya da IMAP erişimi kapalı."
            )
        return "Posta sunucusu isteği reddetti."
    if isinstance(exc, ssl.SSLError):
        return "Güvenli bağlantı kurulamadı (SSL/TLS): port ve IMAP_SSL ayarını kontrol edin."
    if isinstance(exc, TimeoutError):
        return "Posta sunucusu zamanında yanıt vermedi."
    if isinstance(exc, OSError):
        return "Posta sunucusuna ulaşılamadı: adres ve port doğru mu, ağ erişimi var mı?"
    return f"Beklenmeyen hata ({type(exc).__name__})."


def _utf7(name: str) -> str:
    """IMAP klasör adı kodlaması (değiştirilmiş UTF-7): "Gönderilmiş Postalar" -> "G&APY-nderilmi&AV8- Postalar"."""
    out, buf = [], ""

    def flush() -> None:
        nonlocal buf
        if buf:
            out.append(
                "&" + base64.b64encode(buf.encode("utf-16-be")).decode().rstrip("=").replace("/", ",") + "-"
            )
            buf = ""

    for ch in name:
        if 0x20 <= ord(ch) <= 0x7E:
            flush()
            out.append("&-" if ch == "&" else ch)
        else:
            buf += ch
    flush()
    return "".join(out)


_LIST_RE = re.compile(rb'^\((?P<flags>[^)]*)\)\s+(?:"(?P<sep>[^"]*)"|NIL)\s+(?P<name>.+)$')


def find_sent_folder(conn) -> str | None:
    """``\\Sent`` işaretli klasörün (ham, kodlanmış) adı; yoksa yaygın adlar denenir."""
    status, data = conn.list()
    if status != "OK":
        return None
    names: list[str] = []
    for item in data or []:
        raw = item if isinstance(item, bytes) else (item[0] if item else b"")
        m = _LIST_RE.match(raw.strip())
        if not m:
            continue
        name = m.group("name").strip().strip(b'"').decode("ascii", "replace")
        if b"\\sent" in m.group("flags").lower():
            return name
        names.append(name)
    for guess in ("Sent", "Sent Items", "Sent Mail", "[Gmail]/Sent Mail", "INBOX.Sent"):
        if guess in names:
            return guess
    return None


def connect(cfg: MailboxConfig, factory: Callable | None = None, folder: str | None = None):
    """Oturum açmış, klasörü **salt okunur** seçmiş bir IMAP bağlantısı ve UIDVALIDITY döndürür.

    ``folder``: varsayılan ``cfg.folder``; ``"auto"`` Gönderilmiş klasörünü sunucudan bulur."""
    make = factory or (
        lambda: (
            imaplib.IMAP4_SSL(
                cfg.host, cfg.port, timeout=CONNECT_TIMEOUT, ssl_context=ssl.create_default_context()
            )
            if cfg.ssl
            else imaplib.IMAP4(cfg.host, cfg.port, timeout=CONNECT_TIMEOUT)
        )
    )
    try:
        conn = make()
        conn.login(cfg.user, cfg.password)
        target = folder or cfg.folder
        if target == "auto":
            raw_name = find_sent_folder(conn)
            if raw_name is None:
                conn.logout()
                raise MailboxError("Gönderilmiş klasörü bulunamadı; IMAP_SENT_FOLDER ile adını yazın.")
        else:
            if '"' in target or "\\" in target:
                raise MailboxError("Klasör adında geçersiz karakter var.")
            raw_name = _utf7(target)
        status, _ = conn.select(f'"{raw_name}"', readonly=True)
        if status != "OK":
            conn.logout()
            raise MailboxError(f"Klasör açılamadı: {target}")
        status, data = conn.response("UIDVALIDITY")
        validity = int(data[0]) if status == "UIDVALIDITY" and data and data[0] else 0
    except MailboxError:
        raise
    except Exception as exc:  # noqa: BLE001 - imaplib/ssl/socket hatalarını tek mesaja indirger
        raise MailboxError(_short(exc)) from exc
    return conn, validity


def _uids(data) -> list[int]:
    out: list[int] = []
    for chunk in data or []:
        if isinstance(chunk, bytes):
            out += [int(x) for x in chunk.split() if x.isdigit()]
    return sorted(set(out))


def _sizes(conn, uids: list[int]) -> dict[int, int]:
    """Ham e-posta boyutları (büyük e-postaları indirmeden elemek için)."""
    if not uids:
        return {}
    status, data = conn.uid("FETCH", ",".join(map(str, uids)), "(RFC822.SIZE)")
    sizes: dict[int, int] = {}
    if status != "OK":
        return sizes
    for item in data or []:
        raw = item if isinstance(item, bytes) else (item[0] if item else b"")
        u, z = _SIZE_RE.search(raw), _SIZE_VAL_RE.search(raw)
        if u and z:
            sizes[int(u.group(1))] = int(z.group(1))
    return sizes


def list_new_uids(conn, last_uid: int, since: datetime | None) -> list[int]:
    """``last_uid``'den büyük UID'ler (yoksa ``since`` tarihinden itibaren olanlar), küçükten büyüğe."""
    if last_uid > 0:
        status, data = conn.uid("SEARCH", None, f"UID {last_uid + 1}:*")
        # IMAP, "N:*" aralığında son iletiyi (N'den küçük olsa bile) döndürür: süz.
        return [u for u in _uids(data) if u > last_uid] if status == "OK" else []
    day = (since or datetime.now(UTC) - timedelta(days=7)).strftime("%d-%b-%Y")
    status, data = conn.uid("SEARCH", None, "SINCE", day)
    return _uids(data) if status == "OK" else []


def fetch_raw(conn, uid: int) -> bytes | None:
    """İletinin ham baytları; ``BODY.PEEK`` olduğundan okundu işareti konmaz."""
    status, data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
    if status != "OK":
        return None
    for item in data or []:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
            return item[1]
    return None


def fetch_by_message_id(cfg: MailboxConfig, message_id: str, factory: Callable | None = None) -> bytes | None:
    """Gelen kutusundan Message-ID'si verilen e-postanın ham baytları (salt okunur); bulunamazsa ``None``.

    Elle içe aktarılan ya da başlığında Message-ID olmayan e-postalar posta kutusunda aranamaz."""
    mid = message_id.strip()
    if not mid.startswith("<") or not mid.isascii() or any(c in mid for c in '"\\\r\n'):
        return None
    conn, _ = connect(cfg, factory)
    try:
        status, data = conn.uid("SEARCH", None, "HEADER", "Message-ID", f'"{mid}"')
        uids = _uids(data) if status == "OK" else []
        return fetch_raw(conn, uids[-1]) if uids else None
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass


@dataclass
class PollResult:
    ok: bool = True
    fetched: int = 0
    new_emails: int = 0
    duplicates: int = 0
    documents: int = 0
    skipped: int = 0
    error: str | None = None
    problems: list[str] | None = None


def _state(session: Session, cfg: MailboxConfig, key: str | None = None) -> MailboxState:
    key = key or cfg.key
    st = session.scalar(select(MailboxState).where(MailboxState.key == key))
    if st is None:
        st = MailboxState(key=key)
        session.add(st)
        session.flush()
    return st


def _ignored(mail: ParsedMail, cfg: MailboxConfig) -> bool:
    addr = parseaddr(mail.sender or "")[1].lower()
    return bool(addr) and (
        addr == cfg.user.lower() or any(addr == s or addr.endswith(s) for s in cfg.ignore_senders)
    )


def poll(
    session: Session,
    cfg: MailboxConfig,
    *,
    email_client,
    llm,
    upload_dir,
    factory: Callable | None = None,
    actor: str = "gelen-kutusu",
    now: datetime | None = None,
) -> PollResult:
    """Yeni e-postaları alır, işler ve kaldığı UID'yi kaydeder. Tek tur; hatada durur, ilerleme korunur."""
    res = PollResult(problems=[])
    st = _state(session, cfg)
    now = now or datetime.now(UTC)
    st.last_poll_at = now
    try:
        conn, validity = connect(cfg, factory)
    except MailboxError as exc:
        st.last_error, res.ok, res.error = str(exc)[:MAX_ERROR_LEN], False, str(exc)
        st.failures += 1
        session.commit()
        return res
    try:
        if st.uidvalidity and validity and st.uidvalidity != validity:
            log.warning(
                "posta kutusunun UIDVALIDITY değeri değişti; son %s günden yeniden başlanıyor", cfg.since_days
            )
            st.last_uid = 0
        st.uidvalidity = validity or st.uidvalidity
        since = now - timedelta(days=max(cfg.since_days, 1))
        uids = list_new_uids(conn, st.last_uid, since)
        batch = uids[: max(cfg.max_per_poll, 1)]
        sizes = _sizes(conn, batch)
        for uid in batch:
            res.fetched += 1
            raw = None if sizes.get(uid, 0) > MAX_EML_BYTES else fetch_raw(conn, uid)
            if raw is None:
                res.skipped += 1
                res.problems.append(
                    f"UID {uid}: alınamadı veya {MAX_EML_BYTES // 1024 // 1024} MB'tan büyük, atlandı."
                )
                st.last_uid = uid
                continue
            try:
                mail = parse_eml(raw)
            except ValueError as exc:
                res.skipped += 1
                res.problems.append(f"UID {uid}: {exc}")
                st.last_uid = uid
                continue
            if _ignored(mail, cfg):
                res.skipped += 1
                st.last_uid = uid
                continue
            try:
                out = mailflow.process_mail(
                    session,
                    mail=mail,
                    email_client=email_client,
                    llm=llm,
                    upload_dir=upload_dir,
                    actor=actor,
                    account=cfg.user.lower(),
                )
            except (
                ServiceUnavailable
            ) as exc:  # ajan kapalı veya bütçe dolu: ilerleme kaydedilir, sonra yeniden denenir
                st.last_error, res.ok, res.error = f"E-posta servisi: {exc}"[:MAX_ERROR_LEN], False, str(exc)
                st.failures += 1
                break
            st.last_uid = uid
            if out.duplicate:
                res.duplicates += 1
            else:
                res.new_emails += 1
                res.documents += out.documents
            res.problems += out.problems
            session.commit()  # her e-postadan sonra: yarıda kesilse bile ilerleme kaybolmaz
        if res.ok:
            st.last_ok_at, st.last_error, st.failures = now, None, 0
        st.fetched_total += res.new_emails
        session.commit()
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
    return res


def poll_sent(
    session: Session,
    cfg: MailboxConfig,
    *,
    email_client,
    factory: Callable | None = None,
    now: datetime | None = None,
) -> PollResult:
    """Gönderilmiş klasörünü okur; her yanıtın yalnızca *biçimini* (hitap, kapanış, imza) e-posta ajanına
    öğretir. Gövde saklanmaz, model çağrılmaz, e-posta işlenip belge/analiz oluşturulmaz."""
    res = PollResult(problems=[])
    if not (cfg.configured and cfg.sent_folder):
        return res
    st = _state(session, cfg, cfg.sent_key)
    now = now or datetime.now(UTC)
    st.last_poll_at = now
    try:
        conn, validity = connect(cfg, factory, folder=cfg.sent_folder)
    except MailboxError as exc:
        st.last_error, res.ok, res.error = str(exc)[:MAX_ERROR_LEN], False, str(exc)
        st.failures += 1
        session.commit()
        return res
    try:
        if st.uidvalidity and validity and st.uidvalidity != validity:
            st.last_uid = 0
        st.uidvalidity = validity or st.uidvalidity
        uids = list_new_uids(conn, st.last_uid, now - timedelta(days=max(cfg.sent_since_days, 1)))
        batch = uids[: max(cfg.sent_max_per_poll, 1)]
        sizes = _sizes(conn, batch)
        for uid in batch:
            res.fetched += 1
            raw = None if sizes.get(uid, 0) > MAX_EML_BYTES else fetch_raw(conn, uid)
            mail = None
            if raw is not None:
                try:
                    mail = parse_eml(raw)
                except ValueError:
                    mail = None
            if mail is None or not mail.to:
                res.skipped += 1
                st.last_uid = uid
                continue
            payload = {
                "owner": cfg.user.lower(), "message_id": mail.message_id, "to": mail.to[:500],
                "subject": mail.subject[:500], "body": mail.body[:20_000], "sent_at": mail.received_at,
                "html": mail.html if not mail.body.strip() and mail.html and len(mail.html) <= 200_000 else None,
            }  # fmt: skip
            try:
                out = email_client.add_style_sample(payload)
            except ServiceUnavailable as exc:
                st.last_error, res.ok, res.error = f"E-posta servisi: {exc}"[:MAX_ERROR_LEN], False, str(exc)
                st.failures += 1
                break
            st.last_uid = uid
            if out.get("status") == "stored":
                res.new_emails += 1
            else:
                res.skipped += 1
            session.commit()
        if res.ok:
            st.last_ok_at, st.last_error, st.failures = now, None, 0
        st.fetched_total += res.new_emails
        session.commit()
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
    return res


def test_connection(cfg: MailboxConfig, factory: Callable | None = None) -> tuple[bool, str]:
    """Bağlanır, klasörü açar, ileti sayısını döndürür; hiçbir e-postayı işlemez."""
    if not cfg.configured:
        return False, "IMAP ayarlı değil (IMAP_HOST, IMAP_USER, IMAP_PASSWORD)."
    try:
        conn, _ = connect(cfg, factory)
    except MailboxError as exc:
        return False, str(exc)
    try:
        status, data = conn.uid("SEARCH", None, "ALL")
        count = len(_uids(data)) if status == "OK" else 0
        return True, f"Bağlantı başarılı: «{cfg.folder}» klasöründe {count} e-posta var."
    finally:
        try:
            conn.logout()
        except Exception:  # noqa: BLE001
            pass
