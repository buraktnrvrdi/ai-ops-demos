"""IMAP gelen kutusu: salt okunur, kaldığı yerden devam, mükerrer/büyük/kendi e-postası, hata davranışı."""

import hashlib
import imaplib
import re
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest
from sqlalchemy import select

from docproc import mailbox, outbox
from docproc.db import Document, MailboxState, make_session_factory
from docproc.integrations import ServiceUnavailable
from docproc.settings import Settings
from docproc.worker import Worker
from shared.llm import get_llm

DOCS = Path(__file__).resolve().parents[2] / "sample-data" / "documents"
INVOICE = (DOCS / "doc_06_commercial_invoice.pdf").read_bytes()
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def make_mail(
    subject="Fatura",
    sender="Ayşe <ayse@tedarikci.example>",
    pdf=None,
    mid=None,
    size_pad=0,
    to="satis@firmam.example",
):
    m = EmailMessage()
    m["Subject"], m["From"] = subject, sender
    if to:
        m["To"] = to
    m["Message-ID"] = mid or "<" + hashlib.sha1(f"{subject}|{sender}".encode()).hexdigest()[:16] + "@x>"
    m["Date"] = "Tue, 08 Dec 2026 09:00:00 +0000"
    m.set_content("Merhaba, ekte faturamız var." + "x" * size_pad)
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename="fatura.pdf")
    return m.as_bytes()


class FakeImap:
    """imaplib.IMAP4'ün kullandığımız kısmı; sunucudaki iletiler {uid: (tarih, ham)}."""

    instances = []

    def __init__(self, messages, validity=100, password="dogru", fail_login=False):
        self.messages, self.validity, self.password, self.fail_login = (
            messages,
            validity,
            password,
            fail_login,
        )
        self.selected = None
        self.fetch_calls = []
        self.logged_out = False
        FakeImap.instances.append(self)

    def login(self, user, password):
        if self.fail_login or password != self.password:
            raise imaplib.IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    def select(self, folder, readonly=False):
        self.selected = (folder, readonly)
        return "OK", [str(len(self.messages)).encode()]

    def list(self):
        return "OK", [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\HasNoChildren \\Sent) "/" "[Gmail]/G&APY-nderilmi&AV8- Postalar"',
        ]

    def response(self, name):
        return ("UIDVALIDITY", [str(self.validity).encode()]) if name == "UIDVALIDITY" else (name, [None])

    def uid(self, command, *args):
        if command == "SEARCH":
            if args[1] == "ALL":
                uids = sorted(self.messages)
            elif args[1] == "HEADER":
                assert args[2] == "Message-ID"
                wanted_id = args[3].strip('"').encode()
                uids = sorted(
                    u for u, (_, raw) in self.messages.items() if b"Message-ID: " + wanted_id in raw
                )
            elif args[1] == "SINCE":
                since = datetime.strptime(args[2], "%d-%b-%Y").replace(tzinfo=UTC)
                uids = sorted(u for u, (d, _) in self.messages.items() if d >= since)
            else:
                lo = int(re.match(r"UID (\d+):\*", args[1]).group(1))
                top = max(self.messages) if self.messages else 0
                uids = sorted(
                    {u for u in self.messages if u >= lo} | ({top} if top else set())
                )  # IMAP "N:*" davranışı
            return "OK", [" ".join(map(str, uids)).encode()]
        if command == "FETCH":
            wanted = [int(x) for x in args[0].split(",")]
            self.fetch_calls.append((wanted, args[1]))
            if args[1] == "(RFC822.SIZE)":
                return "OK", [
                    f"{i} (UID {u} RFC822.SIZE {len(self.messages[u][1])})".encode()
                    for i, u in enumerate(wanted, 1)
                ]
            assert args[1] == "(BODY.PEEK[])", "okundu işareti koyan FETCH kullanılmamalı"
            raw = self.messages[wanted[0]][1]
            return "OK", [(f"{wanted[0]} (UID {wanted[0]} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        raise AssertionError(command)

    def logout(self):
        self.logged_out = True


class Agent:
    """E-posta ajanı taklidi: Message-ID'ye göre mükerreri tanır."""

    def __init__(self):
        self.seen, self.processed, self.linked, self.down = {}, [], [], False
        self.styles, self.payloads = [], []

    def process_email(self, payload):
        if self.down:
            raise ServiceUnavailable("Servise ulaşılamadı")
        self.payloads.append(payload)
        mid = payload["message_id"]
        if mid in self.seen:
            return {"email_id": self.seen[mid], "duplicate": True}
        self.seen[mid] = len(self.seen) + 1
        self.processed.append(payload["subject"])
        return {"email_id": self.seen[mid], "duplicate": False}

    def add_style_sample(self, payload):
        if self.down:
            raise ServiceUnavailable("Servise ulaşılamadı")
        if payload["message_id"] in {x["message_id"] for x in self.styles}:
            return {"status": "duplicate"}
        self.styles.append(payload)
        return {"status": "stored"}

    def link_attachment(self, email_id, payload):
        self.linked.append((email_id, payload["filename"]))


@pytest.fixture
def env(tmp_path):
    s = Settings(f"sqlite:///{tmp_path / 'a.db'}", tmp_path / "up", "t")
    return s, make_session_factory(s.database_url)[1]


def cfg(**kw):
    base = {"host": "imap.example", "user": "satis@firmam.example", "password": "dogru", "ssl": True}
    return mailbox.MailboxConfig(**(base | kw))


def run(env, server, agent, config=None, **kw):
    s, sf = env
    with sf() as session:
        return mailbox.poll(
            session, config or cfg(), email_client=agent, llm=get_llm("mock"), upload_dir=s.upload_dir,
            factory=lambda: server, now=NOW, **kw,
        )  # fmt: skip


def old(days):
    return NOW - timedelta(days=days)


def test_first_poll_reads_recent_mail_only_and_is_read_only(env):
    server = FakeImap(
        {
            1: (old(30), make_mail("Çok eski")),
            2: (old(2), make_mail("Yeni fatura", pdf=INVOICE)),
            3: (old(1), make_mail("Sipariş")),
        }
    )
    agent = Agent()
    res = run(env, server, agent)
    assert res.ok and (res.new_emails, res.documents) == (2, 1)
    assert agent.processed == ["Yeni fatura", "Sipariş"] and agent.linked == [(1, "fatura.pdf")]
    assert server.selected == ('"INBOX"', True)  # salt okunur seçildi
    assert server.logged_out
    s, sf = env
    with sf() as session:
        doc = session.scalars(select(Document)).one()
        assert doc.source_ref == "email:1" and doc.status in ("pending_review", "auto_approved")
        assert session.scalars(select(MailboxState)).one().last_uid == 3


def test_next_poll_continues_from_last_uid_and_skips_duplicates(env):
    msgs = {1: (old(1), make_mail("A")), 2: (old(1), make_mail("B"))}
    agent = Agent()
    run(env, FakeImap(msgs), agent)
    assert agent.processed == ["A", "B"]
    # yeni ileti gelir; ayrıca "N:*" davranışı son iletiyi tekrar döndürür ama süzülür
    msgs[3] = (old(0), make_mail("C"))
    server = FakeImap(msgs)
    res = run(env, server, agent)
    assert agent.processed == ["A", "B", "C"] and res.new_emails == 1
    assert [c[0] for c in server.fetch_calls if c[1] == "(BODY.PEEK[])"] == [[3]]
    # değişiklik yoksa hiçbir şey çekilmez
    server2 = FakeImap(msgs)
    assert run(env, server2, agent).fetched == 0 and not server2.fetch_calls


def test_same_message_id_in_another_uid_counts_as_duplicate(env):
    agent = Agent()
    run(env, FakeImap({1: (old(1), make_mail("A", mid="<ayni@x>"))}), agent)
    res = run(
        env,
        FakeImap(
            {1: (old(1), make_mail("A", mid="<ayni@x>")), 2: (old(0), make_mail("A kopya", mid="<ayni@x>"))}
        ),
        agent,
    )
    assert res.duplicates == 1 and res.new_emails == 0


def test_own_address_and_ignored_senders_are_skipped(env):
    msgs = {
        1: (old(1), make_mail("Giden kopya", sender="satis@firmam.example")),
        2: (old(1), make_mail("Bülten", sender="bot@noreply.example")),
        3: (old(1), make_mail("Gerçek", sender="Müşteri <m@musteri.example>")),
    }
    agent = Agent()
    res = run(env, FakeImap(msgs), agent, cfg(ignore_senders=("@noreply.example",)))
    assert agent.processed == ["Gerçek"] and res.skipped == 2


def test_oversized_message_is_skipped_not_downloaded(env, monkeypatch):
    monkeypatch.setattr(mailbox, "MAX_EML_BYTES", 2000)
    server = FakeImap({1: (old(1), make_mail("Dev", size_pad=5000)), 2: (old(1), make_mail("Normal"))})
    agent = Agent()
    res = run(env, server, agent)
    assert agent.processed == ["Normal"] and res.skipped == 1 and "atlandı" in res.problems[0]
    assert [c[0] for c in server.fetch_calls if c[1] == "(BODY.PEEK[])"] == [[2]]  # büyük ileti indirilmedi


def test_wrong_password_gives_clear_error_without_leaking_it(env):
    res = run(env, FakeImap({}, password="baska"), Agent(), cfg(password="yanlis-sifre"))
    assert not res.ok and "Giriş reddedildi" in res.error and "yanlis-sifre" not in res.error
    s, sf = env
    with sf() as session:
        st = session.scalars(select(MailboxState)).one()
        assert st.failures == 1 and "yanlis-sifre" not in (st.last_error or "")


def test_email_service_down_keeps_progress_and_retries(env):
    msgs = {1: (old(1), make_mail("A")), 2: (old(1), make_mail("B")), 3: (old(1), make_mail("C"))}
    agent = Agent()
    orig = agent.process_email

    def flaky(payload):
        if payload["subject"] == "B":
            agent.down = True
        return orig(payload)

    agent.process_email = flaky
    res = run(env, FakeImap(msgs), agent)
    assert not res.ok and agent.processed == ["A"]
    s, sf = env
    with sf() as session:
        assert session.scalars(select(MailboxState)).one().last_uid == 1  # B'den itibaren yeniden denenecek
    agent.down, agent.process_email = False, orig
    res = run(env, FakeImap(msgs), agent)
    assert res.ok and agent.processed == ["A", "B", "C"]
    with sf() as session:
        st = session.scalars(select(MailboxState)).one()
        assert (st.failures, st.last_error, st.last_uid) == (0, None, 3)


def test_uidvalidity_change_restarts_from_recent_days(env):
    agent = Agent()
    run(env, FakeImap({5: (old(1), make_mail("A"))}, validity=1), agent)
    res = run(
        env,
        FakeImap({1: (old(1), make_mail("Yeni kutudaki")), 2: (old(40), make_mail("Eski"))}, validity=2),
        agent,
    )
    assert agent.processed == ["A", "Yeni kutudaki"] and res.new_emails == 1


def test_max_per_poll_limits_a_round(env):
    msgs = {i: (old(1), make_mail(f"M{i}")) for i in range(1, 6)}
    agent = Agent()
    assert run(env, FakeImap(msgs), agent, cfg(max_per_poll=2)).new_emails == 2
    assert run(env, FakeImap(msgs), agent, cfg(max_per_poll=2)).new_emails == 2
    assert run(env, FakeImap(msgs), agent, cfg(max_per_poll=2)).new_emails == 1


def test_connection_test_reports_count_and_failures():
    ok, text = mailbox.test_connection(cfg(), lambda: FakeImap({1: (NOW, b""), 2: (NOW, b"")}))
    assert ok and "2 e-posta" in text
    ok, text = mailbox.test_connection(cfg(password="x"), lambda: FakeImap({}))
    assert not ok and "Giriş reddedildi" in text
    ok, text = mailbox.test_connection(mailbox.MailboxConfig(), None)
    assert not ok and "ayarlı değil" in text


def test_network_errors_become_readable_messages():
    def boom():
        raise OSError("Connection refused")

    ok, text = mailbox.test_connection(cfg(), boom)
    assert not ok and "ulaşılamadı" in text


def test_settings_from_env_and_worker_needs_a_mailbox(monkeypatch, tmp_path):
    for k, v in {
        "IMAP_HOST": "imap.gmail.com",
        "IMAP_USER": "a@b.c",
        "IMAP_PASSWORD": "pw",
        "IMAP_IGNORE_SENDERS": "@x.com, y@z.com",
    }.items():
        monkeypatch.setenv(k, v)
    s = Settings.from_env()
    c = mailbox.MailboxConfig.from_settings(s)
    assert (
        c.configured
        and c.port == 993
        and c.ssl
        and c.folder == "INBOX"
        and c.ignore_senders == ("@x.com", "y@z.com")
    )
    assert (
        Worker(s, make_session_factory(f"sqlite:///{tmp_path / 'w.db'}")[1], get_llm("mock")).needed is True
    )
    monkeypatch.delenv("IMAP_PASSWORD")
    assert not mailbox.MailboxConfig.from_settings(Settings.from_env()).configured


def test_repeated_failures_send_one_notification_per_day(env, monkeypatch):
    s, sf = env
    outbox.configure(Settings("sqlite://", Path("."), "x", slack_webhook_url="https://h.example/x"))
    try:
        w = Worker(s, sf, get_llm("mock"), Agent())
        with sf() as session:
            for _ in range(4):
                w.poll_mailbox(session, cfg(password="yanlis"), lambda: FakeImap({}))
            jobs = list(session.scalars(select(outbox.OutboxJob)))
        assert len(jobs) == 1 and "Gelen kutusu okunamıyor" in jobs[0].payload
    finally:
        outbox.configure(Settings("sqlite://", Path("."), "x"))


# -- Gönderilmiş klasörü: kullanıcının üslubunu öğrenmek için ---------------------------------------------
SENT = "[Gmail]/G&APY-nderilmi&AV8- Postalar"


def run_sent(env, server, agent, **kw):
    s, sf = env
    with sf() as session:
        return mailbox.poll_sent(
            session,
            cfg(sent_folder=kw.pop("folder", "auto")),
            email_client=agent,
            factory=lambda: server,
            now=NOW,
        )


def test_utf7_encodes_turkish_folder_names():
    assert mailbox._utf7("Gönderilmiş Postalar") == "G&APY-nderilmi&AV8- Postalar"
    assert mailbox._utf7("INBOX") == "INBOX" and mailbox._utf7("A&B") == "A&-B"


def test_auto_finds_the_sent_folder_by_flag_and_opens_it_read_only(env):
    msgs = {
        1: (
            old(3),
            make_mail("Re: teklif", sender="satis@firmam.example", to="Ahmet Yılmaz <ahmet@atlas.example>"),
        )
    }
    server = FakeImap(msgs)
    res = run_sent(env, server, Agent())
    assert res.ok and server.selected == (f'"{SENT}"', True)


def test_sent_mail_teaches_style_and_is_not_analyzed_as_incoming(env):
    body_mail = make_mail(
        "Re: teklif", sender="satis@firmam.example", to="Ahmet Yılmaz <ahmet@atlas.example>"
    )
    msgs = {
        1: (old(3), body_mail),
        2: (old(2), make_mail("Re: sipariş", sender="satis@firmam.example", to=None)),
    }
    agent = Agent()
    res = run_sent(env, FakeImap(msgs), agent)
    assert res.ok and res.new_emails == 1 and res.skipped == 1  # Kime başlığı olmayan atlandı
    assert agent.processed == [] and agent.linked == []  # gelen kutusu gibi analiz/belge üretilmedi
    p = agent.styles[0]
    assert (
        p["owner"] == "satis@firmam.example"
        and p["to"].startswith("Ahmet Yılmaz")
        and "ekte faturamız" in p["body"]
    )
    s, sf = env
    with sf() as session:  # gelen kutusu durumundan ayrı bir kayıt
        st = session.scalars(select(MailboxState)).one()
        assert st.key.endswith("|gonderilmis") and st.last_uid == 2


def test_sent_poll_resumes_and_respects_service_outage(env):
    msgs = {
        1: (old(3), make_mail("Re: a", sender="satis@firmam.example", to="a@x.example")),
        2: (old(2), make_mail("Re: b", sender="satis@firmam.example", to="b@x.example")),
    }
    agent = Agent()
    agent.down = True
    assert not run_sent(env, FakeImap(msgs), agent).ok
    agent.down = False
    assert run_sent(env, FakeImap(msgs), agent).new_emails == 2
    server = FakeImap(msgs)
    assert run_sent(env, server, agent).fetched == 0 and not server.fetch_calls


def test_sent_poll_is_off_by_default_and_for_explicit_names(env):
    s, sf = env
    with sf() as session:
        assert (
            mailbox.poll_sent(session, cfg(), email_client=Agent(), factory=lambda: FakeImap({})).fetched == 0
        )
    server = FakeImap({1: (old(1), make_mail("Re: a", sender="satis@firmam.example", to="a@x.example"))})
    assert (
        run_sent(env, server, Agent(), folder="Gönderilmiş").ok
        and server.selected[0] == '"G&APY-nderilmi&AV8-"'
    )


def test_incoming_mail_carries_the_account_for_style_profile(env):
    agent = Agent()
    run(env, FakeImap({1: (old(1), make_mail("Fatura"))}), agent)
    assert agent.payloads[0]["account"] == "satis@firmam.example"


def test_worker_reads_sent_folder_only_when_configured(env, monkeypatch):
    s, sf = env
    calls = []
    monkeypatch.setattr(mailbox, "poll_sent", lambda *a, **k: calls.append(1))
    monkeypatch.setattr(mailbox, "poll", lambda *a, **k: mailbox.PollResult())
    for k, v in {"IMAP_HOST": "h", "IMAP_USER": "u@x.c", "IMAP_PASSWORD": "p"}.items():
        monkeypatch.setenv(k, v)
    w = Worker(Settings.from_env(), sf, get_llm("mock"), Agent())
    w.run_once()
    assert calls == []
    monkeypatch.setenv("IMAP_SENT_FOLDER", "auto")
    w2 = Worker(Settings.from_env(), sf, get_llm("mock"), Agent())
    w2.run_once()
    assert calls == [1]


# -- Message-ID ile tek e-postayı yeniden okuma (yeniden analiz için) -----------------------------------
def test_fetch_by_message_id_finds_the_mail_read_only():
    mail = make_mail(subject="Ödeme", mid="<abc123@x>")
    server = FakeImap({1: (NOW, make_mail(subject="Başka")), 2: (NOW, mail)})
    raw = mailbox.fetch_by_message_id(cfg(), "<abc123@x>", factory=lambda: server)
    assert raw == mail
    assert server.selected[1] is True  # salt okunur seçildi
    assert server.logged_out
    assert all(call[1] == "(BODY.PEEK[])" for call in server.fetch_calls)


def test_fetch_by_message_id_returns_none_when_missing_or_unsearchable():
    server = FakeImap({1: (NOW, make_mail(mid="<var@x>"))})
    assert mailbox.fetch_by_message_id(cfg(), "<yok@x>", factory=lambda: server) is None
    for bad in ("yapistir-abc", '<a"b@x>', "<ü@x>", "<a\\b@x>", ""):
        untouched = FakeImap({})
        assert mailbox.fetch_by_message_id(cfg(), bad, factory=lambda u=untouched: u) is None
        assert untouched.selected is None  # geçersiz kimlikle sunucuya hiç gidilmedi


def test_ai_calls_get_a_long_timeout_and_a_timeout_has_its_own_message(monkeypatch):
    from docproc import integrations as ig

    seen = {}

    def fake(method, url, token=None, body=None, timeout=10):
        seen[url.rsplit("/", 1)[-1]] = timeout
        return b"{}"

    monkeypatch.setattr(ig, "_request", fake)
    client = ig.EmailAgentClient("http://x", "t")
    client.reanalyze_email(1, {})
    client.process_email({})
    client.stats()
    assert (
        seen["reanalyze"] == ig.AI_TIMEOUT >= 60 and seen["process"] == ig.AI_TIMEOUT and seen["stats"] == 10
    )

    class Slow:
        def open(self, req, timeout):
            raise TimeoutError

    monkeypatch.undo()
    monkeypatch.setattr(ig, "_OPENER", Slow())
    with pytest.raises(ig.ServiceUnavailable, match="zamanında yanıt vermedi"):
        ig._request("GET", "http://x/y")
