# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Kullanıcıya özel üslup: bir çalışanın geçmişte yazdığı yanıtlardan hitap, ton ve kapanışı öğrenir.

Gizlilik ve güvenlik ilkeleri:

* **Gövde saklanmaz.** Gönderilmiş e-postadan yalnızca *biçim* çıkarılır: hitap satırı, kapanış cümlesi, imza
  (telefon/e-posta/adres satırları atılır), kelime sayısı, dil, resmiyet. Fiyat, tarih, söz gibi içerik
  hiçbir yerde tutulmaz; taslaktaki bilgi yine yalnızca bilgi tabanından gelir.
* **Model çağrısı yoktur.** Çıkarım kural tabanlıdır: ücretsizdir, tekrarlanabilirdir, kişisel veri üçüncü
  tarafa gitmez. Profil, taslağı yazan modele yalnızca kısa bir üslup notu olarak verilir.
* Profil içindeki metinler *veridir*; tek satıra indirilir, uzunluğu sınırlanır, ayraç/talimat izleri atılır.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from statistics import median

STYLE_MARKER = "=== ÜSLUP PROFİLİ ==="
MIN_WORDS = 5  # bundan kısa gönderilmiş e-posta (ör. "Tamam, teşekkürler") üslup örneği sayılmaz
MIN_SAMPLES_FOR_GENERAL = 3  # genel profil için en az örnek; tek alıcıya özel hitap 1 örnekle de kullanılır
KEEP_PER_OWNER = 300
MAX_LINE = 100

_GREETING_RE = re.compile(
    r"^(sayın|sn\.?|sevgili|merhaba|merhabalar|selam|selamlar|iyi günler|günaydın|iyi akşamlar|dear|hi|hello|hey|"
    r"good (?:morning|afternoon|evening))\b",
    re.IGNORECASE,
)
_CLOSING_RE = re.compile(
    r"^(saygılarımla|saygılarımızla|saygılar|iyi çalışmalar|iyi günler dilerim|iyi günler|iyi akşamlar|"
    r"kolay gelsin|selamlar|sevgilerle|teşekkürler|teşekkür ederim|teşekkür ederiz|başarılar|hayırlı işler|"
    r"best regards|kind regards|warm regards|regards|sincerely|yours sincerely|yours faithfully|thanks|"
    r"thank you|cheers|best)\b",
    re.IGNORECASE,
)
_QUOTE_START = re.compile(
    r"^(>|-{2,}\s*(original message|orijinal mesaj)|on .{5,80} wrote:|.{5,80}tarihinde .{3,80} yazdı:|from:|gönderen:|"
    r"-----\s*forwarded)",
    re.IGNORECASE,
)
_AUTO_SUBJECT = re.compile(
    r"^(fwd?:|ilt:|iletilen|automatic reply|otomatik yanıt|out of office|ofis dışında|undeliverable|"
    r"delivery status)",
    re.IGNORECASE,
)
_FORMAL_GREET = {"sayın", "sn", "sn.", "dear"}
_CASUAL_GREET = {"merhaba", "merhabalar", "selam", "selamlar", "hi", "hello", "hey", "günaydın"}
_FORMAL_CLOSE = {"saygılarımla", "saygılarımızla", "saygılar", "best regards", "kind regards", "sincerely",
                 "yours sincerely", "yours faithfully", "warm regards", "regards"}  # fmt: skip
_CASUAL_CLOSE = {"selamlar", "sevgilerle", "cheers", "thanks", "teşekkürler", "kolay gelsin", "başarılar"}
_CONTACT_LINE = re.compile(r"(\d|@|https?://|www\.|\bwhatsapp\b|\btel\b|\bgsm\b|\bmob\b)", re.IGNORECASE)
_TR_CHARS = re.compile(r"[çğıöşüÇĞİÖŞÜ]")  # IGNORECASE yok: Python'da "i" ile "İ" eşleşir
_TR_WORDS = re.compile(r"\b(merhaba|sayın|teşekkür|saygı|selam|için|ile|bir|ve)\b", re.IGNORECASE)


def sanitize(text: str | None, limit: int = MAX_LINE) -> str:
    """Tek satır, kısa, ayraç ve talimat izi olmayan düz metin."""
    t = re.sub(r"\s+", " ", (text or "").replace("===", " ").replace("\x00", " ")).strip()
    t = t.replace("«", "").replace("»", "")  # profil bloğundaki tırnak işaretiyle karışmasın
    return t[:limit]


def strip_quoted(text: str) -> str:
    """Alıntılanan eski yazışmayı ve ileti başlığını atar; yalnızca kişinin kendi yazdığı kısım kalır."""
    out: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if _QUOTE_START.match(line.strip()):
            break
        out.append(line)
    return "\n".join(out).strip()


@dataclass
class Features:
    greeting: str | None = None
    closing: str | None = None
    signature: str | None = None
    words: int = 0
    language: str = "tr"
    formal: bool | None = None
    skip_reason: str | None = None


def extract(text: str, subject: str = "") -> Features:
    """Bir gönderilmiş e-postanın biçim özellikleri. İçerik döndürülmez."""
    f = Features()
    if _AUTO_SUBJECT.match((subject or "").strip()):
        f.skip_reason = "iletilen/otomatik e-posta"
        return f
    own = strip_quoted(text)
    lines = [ln.strip() for ln in own.split("\n") if ln.strip()]
    if not lines:
        f.skip_reason = "boş"
        return f
    body_start, body_end = 0, len(lines)
    first = lines[0]
    if len(first) <= 60 and _GREETING_RE.match(first):
        f.greeting = sanitize(first.rstrip(" ,.:;!") + ("," if not first.endswith(("!", ":")) else first[-1]))
        body_start = 1
    for i in range(len(lines) - 1, max(body_start - 1, len(lines) - 7), -1):
        if len(lines[i]) <= 60 and _CLOSING_RE.match(lines[i]):
            f.closing = sanitize(lines[i].rstrip(" ,.;:!"))
            sig = [
                ln for ln in lines[i + 1 : i + 5]
                if len(ln) <= 80 and not _CONTACT_LINE.search(ln) and not _QUOTE_START.match(ln)
            ]  # fmt: skip
            f.signature = sanitize(" / ".join(sig), 160) or None
            body_end = i
            break
    body = " ".join(lines[body_start:body_end])
    f.words = len(re.findall(r"\w+", body))
    if f.words < MIN_WORDS:
        f.skip_reason = "çok kısa"
    f.language = "tr" if _TR_CHARS.search(own) or _TR_WORDS.search(own) else "en"
    g = (f.greeting or "").split(" ")[0].strip(",.:!").lower()
    c = (f.closing or "").lower()
    marks = [m for m in (
        True if g in _FORMAL_GREET else False if g in _CASUAL_GREET else None,
        True if c in _FORMAL_CLOSE else False if c in _CASUAL_CLOSE else None,
    ) if m is not None]  # fmt: skip
    f.formal = (marks.count(True) > marks.count(False)) if marks.count(True) != marks.count(False) else None
    return f


def generalize_greeting(greeting: str | None, recipient_name: str | None) -> str | None:
    """ "Sayın Ahmet Bey," + alıcı "Ahmet Yılmaz" -> "Sayın {ad} Bey,". Ad bulunamazsa None (genelleştirilemez)."""
    if not greeting or not recipient_name:
        return None
    parts = [p for p in re.split(r"\s+", recipient_name.strip()) if len(p) >= 2]
    if not parts:
        return None
    out, hit = greeting, False
    for token, label in [(parts[0], "{ad}"), *([(parts[-1], "{soyad}")] if len(parts) > 1 else [])]:
        new = re.sub(rf"(?<!\w){re.escape(token)}(?!\w)", label, out, flags=re.IGNORECASE)
        hit, out = hit or new != out, new
    return out if hit else None


@dataclass
class StyleProfile:
    samples: int = 0
    recipient_samples: int = 0
    greeting_for_recipient: str | None = None
    closing_for_recipient: str | None = None
    greeting_pattern: str | None = None  # "Merhaba {ad},"  ({ad} = alıcının adı)
    plain_greeting: str | None = None  # ad içermeyen en sık hitap ("Merhaba,")
    closing: str | None = None
    signature: str | None = None
    median_words: int = 0
    formal: bool | None = None
    languages: dict[str, int] = field(default_factory=dict)
    forced: set[str] = field(
        default_factory=set
    )  # elle yazılmış, öğrenileni ezen alanlar: greeting/closing/signature
    enabled: bool = True

    @property
    def usable(self) -> bool:
        if not self.enabled:
            return False
        return bool(self.forced) or self.recipient_samples >= 1 or self.samples >= MIN_SAMPLES_FOR_GENERAL

    def as_dict(self) -> dict:
        out = {}
        for k in self.__dataclass_fields__:
            v = getattr(self, k)
            out[k] = sorted(v) if isinstance(v, set) else v
        return out | {"usable": self.usable}


def _top(values: list[str | None]) -> str | None:
    counted = Counter(v for v in values if v)
    return counted.most_common(1)[0][0] if counted else None


def build_profile(rows: list, recipient: str | None = None) -> StyleProfile:
    """``rows``: yeniden eskiye StyleSample benzeri nesneler (greeting, closing, signature, words, formal,
    language, recipient_address, recipient_name)."""
    p = StyleProfile(samples=len(rows))
    if not rows:
        return p
    p.languages = dict(Counter(r.language for r in rows))
    p.median_words = int(median(r.words for r in rows))
    votes = [r.formal for r in rows if r.formal is not None]
    p.formal = (
        (votes.count(True) > votes.count(False))
        if votes and votes.count(True) != votes.count(False)
        else None
    )
    p.closing = _top([r.closing for r in rows])
    p.signature = _top([r.signature for r in rows])
    patterns, plains = [], []
    for r in rows:
        g = generalize_greeting(r.greeting, r.recipient_name)
        (patterns if g else plains).append(g or r.greeting)
    p.greeting_pattern = _top(patterns)
    p.plain_greeting = _top(plains)
    if recipient:
        mine = [r for r in rows if r.recipient_address == recipient.lower()]
        p.recipient_samples = len(mine)
        if mine:
            p.greeting_for_recipient, p.closing_for_recipient = mine[0].greeting, mine[0].closing
    return p


def apply_overrides(
    p: StyleProfile, greeting: str | None, closing: str | None, signature: str | None
) -> StyleProfile:
    """Elle yazılmış değerler öğrenileni ezer (alıcıya özel hitap ve kapanış dahil)."""
    if greeting:
        p.greeting_for_recipient, p.greeting_pattern, p.plain_greeting = None, greeting, None
        p.forced.add("greeting")
    if closing:
        p.closing_for_recipient, p.closing = None, closing
        p.forced.add("closing")
    if signature:
        p.signature = signature
        p.forced.add("signature")
    return p


def clean_override(text: str | None, limit: int = MAX_LINE) -> str | None:
    """Kullanıcının yazdığı değeri tek satıra indirir; satır sonları " / " olur."""
    t = sanitize(re.sub(r"[\r\n]+", " / ", text or ""), limit)
    return t or None


def style_block(p: StyleProfile, language: str | None = None) -> str:
    """Modele verilecek kısa üslup notu; yalnızca biçim içerir."""
    if not p.usable:
        return ""
    lines = [
        STYLE_MARKER,
        "(Bu kişinin geçmiş yanıtlarından öğrenildi. YALNIZCA biçim içindir: hitap, ton, uzunluk, kapanış, imza. "
        "Bilgi, rakam veya söz içermez; içerik için bilgi tabanına dayan.)",
    ]
    if "greeting" in p.forced:
        lines.append(
            f"Hitap (her zaman bunu kullan): «{p.greeting_pattern}» ({{ad}} yerine alıcının adı, {{soyad}} yerine soyadı)"
        )
    elif p.greeting_for_recipient:
        lines.append(f"Bu alıcıya önceki hitap: «{p.greeting_for_recipient}»")
    elif p.greeting_pattern:
        lines.append(
            f"Genel hitap kalıbı: «{p.greeting_pattern}» ({{ad}} yerine alıcının adı, {{soyad}} yerine soyadı)"
        )
    elif p.plain_greeting:
        lines.append(f"Genel hitap: «{p.plain_greeting}»")
    if p.formal is not None:
        lines.append(f"Ton: {'resmi' if p.formal else 'samimi'}")
    if p.median_words:
        lines.append(f"Tipik uzunluk: yaklaşık {p.median_words} kelime")
    closing = p.closing_for_recipient or p.closing
    if closing:
        lines.append(f"Kapanış{' (her zaman bunu kullan)' if 'closing' in p.forced else ''}: «{closing}»")
    if p.signature:
        lines.append(f"İmza{' (her zaman bunu kullan)' if 'signature' in p.forced else ''}: «{p.signature}»")
    return "\n".join(lines)
