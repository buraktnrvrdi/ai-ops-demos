# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Arka plan işçisi: klasör izleme, giden kuyruk (muhasebe aktarımı/bildirim), günlük vade özeti ve acil e-posta.

Uygulama açılırken (lifespan) tek bir iş parçacığı başlar; hiçbir özellik ayarlı değilse hiç başlamaz.
Testler ``TestClient`` bağlam yöneticisi olmadan çalıştığından işçi tetiklenmez; görevler tek tek
(``tick_*`` işlevleri) çağrılabilir.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session, sessionmaker

from shared.http_limits import budget_reason
from shared.llm import LLMClient

from . import folderwatch, mailbox, outbox, products
from .panel import upcoming_dues
from .settings import Settings

log = logging.getLogger("docproc.worker")
TZ = ZoneInfo("Europe/Istanbul")
TICK = 5.0
OUTBOX_EVERY = 15.0
EMAIL_EVERY = 120.0


def due_digest_text(rows: list[dict], today: date, days: int) -> str | None:
    if not rows:
        return None
    lines = [f"💳 Ödeme vadeleri ({today.strftime('%d.%m.%Y')}) — {len(rows)} belge"]
    for r in rows[:15]:
        d = r["doc"]
        when = (
            f"{r['late']} gün geçti"
            if r["late"]
            else ("bugün" if r["left"] == 0 else f"{r['left']} gün kaldı")
        )
        amount = products.money(d.total_amount, d.currency) if d.total_amount is not None else "—"
        lines.append(f"• {d.seller_name or d.filename} · {amount} · {when}")
    if len(rows) > 15:
        lines.append(f"… ve {len(rows) - 15} belge daha")
    return "\n".join(lines)


def tick_due_digest(session: Session, now: datetime | None = None) -> bool:
    """Ayarlı saatten sonra günde bir kez vade özetini kuyruğa alır."""
    cfg = outbox.CONFIG
    if "vade" not in cfg.events or not cfg.notify_channels():
        return False
    local = (now or datetime.now(UTC)).astimezone(TZ)
    try:
        hh, mm = (int(x) for x in cfg.daily_at.split(":", 1))
    except ValueError:
        hh, mm = 8, 30
    if (local.hour, local.minute) < (hh, mm):
        return False
    today = local.date()
    rows = upcoming_dues(session, today, days=cfg.due_days, limit=200)
    text = due_digest_text(rows, today, cfg.due_days)
    if text is None:
        return False
    added = outbox.enqueue_notice(session, "vade", text, dedupe=f"vade:{today.isoformat()}")
    session.commit()
    return bool(added)


def tick_urgent_emails(session: Session, email_client, now: datetime | None = None) -> int:
    """E-posta servisindeki acil e-postaları bildirir (her e-posta bir kez)."""
    cfg = outbox.CONFIG
    if "acil" not in cfg.events or not cfg.notify_channels() or email_client is None:
        return 0
    try:
        emails = email_client.emails(oncelik="acil")
    except Exception as exc:  # noqa: BLE001 - e-posta servisi kapalı olabilir; işçi durmasın
        log.info("acil e-postalar okunamadı: %s", type(exc).__name__)
        return 0
    added = 0
    for e in emails[:30]:
        text = f"🚨 Acil e-posta: {e.get('konu', '')}\nGönderen: {e.get('gonderen', '')}\n{e.get('ozet', '')}"
        added += outbox.enqueue_notice(session, "acil", text.strip(), dedupe=f"acil:{e.get('id')}")
    session.commit()
    return added


class Worker:
    def __init__(self, settings: Settings, session_factory: sessionmaker, llm: LLMClient, email_client=None):
        self.s = settings
        self.sf = session_factory
        self.llm = llm
        self.email_client = email_client
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last: dict[str, float] = {}

    @property
    def needed(self) -> bool:
        return bool(
            self.s.worker_enabled
            and (
                self.s.watch_dir
                or outbox.CONFIG.active
                or mailbox.MailboxConfig.from_settings(self.s).configured
            )
        )

    def start(self) -> None:
        if not self.needed or self._thread:
            return
        self._thread = threading.Thread(target=self._loop, name="docproc-worker", daemon=True)
        self._thread.start()
        log.info(
            "arka plan işçisi başladı (klasör=%s, kanal=%s)",
            self.s.watch_dir or "-",
            outbox.CONFIG.notify_channels(),
        )

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _due(self, name: str, every: float) -> bool:
        now = time.monotonic()
        if now - self.last.get(name, -1e9) >= every:
            self.last[name] = now
            return True
        return False

    def _guard(self, label: str, fn: Callable[[Session], object]) -> None:
        try:
            with self.sf() as session:
                fn(session)
        except Exception:  # noqa: BLE001 - bir görevin hatası diğerlerini durdurmasın
            log.exception("işçi görevi hata verdi: %s", label)

    def run_once(self) -> None:
        if self.s.watch_dir and self._due("watch", self.s.watch_interval_seconds):
            self._guard(
                "klasor",
                lambda s: folderwatch.scan(
                    Path(self.s.watch_dir), s, self.s.upload_dir, self.llm, budget_check=budget_reason
                ),
            )
        if outbox.CONFIG.active and self._due("outbox", OUTBOX_EVERY):
            self._guard("kuyruk", outbox.process_due)
        if outbox.CONFIG.notify_channels() and self._due("vade", 300):
            self._guard("vade", tick_due_digest)
        cfg = mailbox.MailboxConfig.from_settings(self.s)
        if cfg.configured and self.email_client is not None and self._due("posta", cfg.poll_seconds):
            self._guard("posta", lambda s: self.poll_mailbox(s, cfg))
        if cfg.configured and cfg.sent_folder and self.email_client is not None:
            if self._due("gonderilmis", max(cfg.poll_seconds, 600)):
                self._guard(
                    "gonderilmis", lambda s: mailbox.poll_sent(s, cfg, email_client=self.email_client)
                )
        if self.email_client is not None and self._due("acil", EMAIL_EVERY):
            self._guard("acil", lambda s: tick_urgent_emails(s, self.email_client))

    def poll_mailbox(self, session: Session, cfg: mailbox.MailboxConfig, factory=None) -> mailbox.PollResult:
        """Gelen kutusunu bir tur okur; üst üste 3 başarısızlıkta (günde bir kez) bildirim gönderir."""
        res = mailbox.poll(
            session,
            cfg,
            email_client=self.email_client,
            llm=self.llm,
            upload_dir=self.s.upload_dir,
            factory=factory,
        )
        if not res.ok:
            st = mailbox._state(session, cfg)
            if st.failures >= 3 and outbox.CONFIG.notify_channels():
                today = datetime.now(TZ).date().isoformat()
                outbox.enqueue_notice(
                    session,
                    "hata",
                    f"📭 Gelen kutusu okunamıyor ({st.failures} tur): {res.error}",
                    dedupe=f"posta:{today}",
                )
                session.commit()
        return res

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.run_once()
            self._stop.wait(TICK)
