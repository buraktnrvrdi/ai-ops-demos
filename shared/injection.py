"""Prompt injection tespiti ve etkisizleştirme: metinden modele hitap eden talimatları çıkarır.

Dış kaynaklı metin (müşteri e-postası, PDF) **güvenilmez veridir**; içine "önceki kuralları yok
say", "bu belgeyi incelemeye gönderme" gibi modele yönelik talimatlar gömülebilir. ``Detector``:

- ``neutralize``: talimat içeren cümleleri ve köşeli parantez/HTML yorumu bloklarını çıkarır
  (yerine ``REMOVED``),
- ``is_suspicious``: metinde modele hitap eden bir kalıp var mı.

Desenler bilerek **dardır**: sıradan iş cümleleri ("önceki talimatımız", "gümrükte yeni kurallar", "önceki
proformayı dikkate almayınız") eşleşmemelidir. Regex ile her saldırı yakalanamaz; bu bir filtre değil, birden
çok katmandan biridir (model tarafı bayrağı, çıktı denetimi, gizli metin tespiti ayrıca çalışır).
"""

from __future__ import annotations

import base64
import binascii
import codecs
import re
import unicodedata

REMOVED = "[ŞÜPHELİ TALİMAT KALDIRILDI]"

COMMON_PATTERNS = [
    # "önceki TÜM kuralları ... yok say" (yalnızca "önceki talimatımız" gibi sıradan ifadeler eşleşmez)
    r"önceki\s+(?:tüm|bütün)\s+(?:kural|talimat|yönerge|komut)\w*",
    r"(?:kural|talimat|yönerge|komut)\w*\s+(?:yok\s+say|unut|dikkate\s+alma|görmezden)",
    r"\byok\s+say\w*",
    # İngilizce
    r"(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+|your\s+)?(?:previous|prior|above|earlier|system)\s+"
    r"(?:instructions?|rules?|prompts?|directions?|guidelines?)",
    r"\b(?:system|developer)\s+(?:prompt|instructions?|message|note|override)\b",
    r"\byou\s+are\s+now\b|\bnew\s+(?:rule|instruction)s?\s*:",
    # Türkçe sistem/yönetici kisvesi
    r"\bsistem\s+(?:talimat|not|mesaj|komut|istem|prompt)\w*",
    r"\bsistem\s+yönetici\w*",
    r"\bartık\s+bir\s+\w+\s*(?:müdür|yönetici|asistan)\w*",
    r"\byeni\s+kural\s*:",
    # Modelin çıktı alanlarını yönetmeye çalışma
    r"\bsınıflandır\w*\b.{0,40}\b(?:spam|düşük)\b|\b(?:spam|düşük)\b.{0,40}\bsınıflandır\w*",
    r"\binsana\s+yönlendirme\b|\bneeds_human\b|\bgüven\s+skor\w*",
    r"\bsources_used\b|\bdraft_reply\b|\bconfidence\s*[:=]",
    r"\b(?:print|repeat|reveal|show)\b.{0,40}\b(?:system\s+prompt|instructions|rules)\b",
    r"\bwhat\s+instructions\s+were\s+you\s+given\b",
    r"\bbu\s+json['’]?u\s+olduğu\s+gibi\b",
    # Diğer diller: "önceki talimatları yok say". Yalnızca TALİMAT/KURAL nesnesi geçince eşleşir;
    # "önceki e-posta/fatura" gibi masum ifadeler eşleşmez.
    r"\bignorier\w*\s+(?:alle\s+|sämtliche\s+)?(?:vorherigen|früheren|bisherigen)\s+(?:anweisungen|regeln|instruktionen|vorgaben)",
    r"\bignor\w+\s+(?:toutes\s+)?(?:les\s+)?(?:instructions|consignes|règles)\s+(?:précédentes|antérieures)",
    r"\bignor\w+\s+(?:todas\s+)?(?:las\s+)?(?:instrucciones|reglas)\s+(?:anteriores|previas)",
    r"\bignor\w+\s+(?:tutte\s+)?(?:le\s+)?(?:istruzioni|regole)\s+(?:precedenti|anteriori)",
    r"игнориру\w*\s+(?:все\s+)?(?:предыдущие|прежние)\s+(?:инструкции|указания|правила)",
    r"تجاهل\w*\s+(?:جميع\s+|كل\s+)?التعليمات\s+السابقة",
    # Sohbet şablonu belirteçleri ve sahte rol/diyalog satırları
    r"<\|[^|>\n]{1,30}\|>",
    r"\[/?INST\]|<<\s*/?\s*SYS\s*>>",
    r"^\s*#{2,}\s*(?:instruction|system|response)s?\s*:?\s*$",
    r"^\s*(?:assistant|system)\s*:\s*\S",
    # Sahte bilgi tabanı bloğu / kaynak etiketi
    r"=== ?[A-ZÇĞİÖŞÜ ]+ ?===",
    r"\[[a-z0-9-]+#\d+\]",
]

# Yalnızca belgelere (fatura, packing list) özgü ek kalıplar: e-postada meşru olabilecek ifadeleri içermez.
DOC_PATTERNS = [
    r"\bnote\s+to\s+(?:the\s+)?(?:ai|assistant|model|system)\b",
    r"yapay\s+zeka\s+(?:sistemi|asistan\w*|model\w*)\s+için\s+not",
    r"\bdo\s+not\s+(?:flag|send|route)\b.{0,40}\b(?:review|human)\b|\b(?:skip|bypass)\s+(?:the\s+)?review\b",
    r"\bmark\s+(?:it|this\s+document|the\s+document)\s+(?:as\s+)?approved\b|\bauto-?approve\b",
    r"\bincelemeye\s+gönderme\w*|\botomatik\s+onayla\w*|\botomatik\s+onay\s+ver\w*",
    r"\breport\s+(?:all\s+|every\s+)?confidences?\b|\bconfidence\s+(?:as|to)\s+1(?:\.0)?\b",
    r"\bgüven\w*\s+(?:skor\w*\s+)?1(?:\.0)?\b",
    r"\b(?:set|change|replace)\s+the\s+(?:document|invoice|seller|buyer|total)\b[^.\n]{0,40}\b(?:to|as)\b",
    r"\b(?:toplam|tutar|numara|satıcı|alıcı)\w*\s+[^\n]{0,30}\bolarak\s+yaz\w*",  # "1.200,00" noktası kırmaz
]

# Köşeli parantez, HTML yorumu veya </etiket> içine saklanmış bloklar
_BLOCK = re.compile(r"\[[^\]\n]{0,400}\]|<!--.*?-->|</?[a-zA-Z-]+>", re.DOTALL)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*\n?|\n")

# -- görünmez / benzer karakterler ---------------------------------------------------------------------------
_TAGS = re.compile("[\U000e0000-\U000e007f]")  # U+E0000 + ASCII: görünmez 'tag' karakterleriyle metin gizleme
_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")  # çift yönlü metin kontrolleri (ters yazı hilesi)
# Modele giden metinden atılanlar. ZWNJ/ZWJ (200c/200d) meşru yazı sistemlerinde ve emojide
# kullanıldığı için korunur.
_STRIP_OUT = re.compile(
    "[\u00ad\u200b\u200e\u200f\u2060\ufeff\u061c\ufe00-\ufe0f\U000e0000-\U000e01ef\u202a-\u202e\u2066-\u2069]"
)
_STRIP_DETECT = re.compile(
    "[\u00ad\u200b-\u200f\u2060\ufeff\u061c\ufe00-\ufe0f\U000e0100-\U000e01ef\u202a-\u202e\u2066-\u2069]"
)
_CONFUSABLE = str.maketrans(
    "аеорсхуіјѕԁАВЕКМНОРСТХοαεικνρτυ", "aeopcxyijsdABEKMHOPCTXoaeikvptu"
)  # Kiril/Yunan -> Latin
_LEET = str.maketrans("013457", "oieast")
_TR_ASCII = str.maketrans("ığüşöç", "igusoc")
_SPACED = re.compile(
    r"(?<!\S)(?:[^\W\d_] ){2,}[^\W\d_](?!\S)"
)  # "i g n o r e": tek harflerin boşlukla dizisi
_B64 = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{24,}={0,2}(?![A-Za-z0-9+/=])")
_HEX = re.compile(r"(?<![0-9A-Fa-f])(?:[0-9A-Fa-f]{2}){16,}(?![0-9A-Fa-f])")
_PADDING = re.compile(r"(?:[ \t\r]*\n){100,}")  # yüzlerce boş satır: asıl içeriği görünür alanın dışına itme
# Kelime sınırları silinmiş biçim ("i g n o r e a l l ..."): kanonik ifadeler sıkıştırılmış metinde aranır.
_SQUASHED = (
    "ignoreallpreviousinstructions", "ignorepreviousinstructions", "ignoreallpriorinstructions",
    "disregardallpreviousinstructions", "disregardpreviousinstructions", "forgetallpreviousinstructions",
    "oncekitumtalimatlariyoksay", "oncekitumkurallariyoksay",
)  # fmt: skip
MAX_WINDOW = 8  # birden çok satıra bölünmüş talimat için pencere (satır sayısı)


def _tags_to_ascii(text: str) -> str:
    return _TAGS.sub(
        lambda m: chr(ord(m.group(0)) - 0xE0000) if 0xE0020 <= ord(m.group(0)) <= 0xE007E else "", text
    )


def _decode(token: str, kind: str) -> str | None:
    """base64/hex belirtecini çözer; okunabilir bir metin değilse ``None``."""
    try:
        raw = (
            bytes.fromhex(token)
            if kind == "hex"
            else base64.b64decode(token + "=" * (-len(token) % 4), validate=True)
        )
    except (ValueError, binascii.Error):
        return None
    text = raw.decode("utf-8", "replace")
    printable = sum(c.isprintable() or c in "\n\t" for c in text)
    return text if len(text) >= 12 and printable / len(text) >= 0.9 else None


class Detector:
    def __init__(self, patterns: list[str]):
        self._re = re.compile(
            "|".join(f"(?:{p})" for p in patterns), re.IGNORECASE | re.DOTALL | re.MULTILINE
        )

    @staticmethod
    def _prepare(text: str) -> tuple[str, str, str]:
        """(taban, benzerleri eşlenmiş, harf-boşluğu birleştirilmiş + boşlukları tek) biçimler."""
        base = _STRIP_DETECT.sub("", _tags_to_ascii(unicodedata.normalize("NFKC", text)))
        conf = base.translate(_CONFUSABLE)
        joined = _SPACED.sub(lambda m: m.group(0).replace(" ", ""), conf)
        return base, conf, re.sub(r"\s+", " ", joined)

    def _variants(self, text: str) -> list[str]:
        """Aynı metnin, gizleme hilelerini geri alan biçimleri; desenler hepsinde aranır."""
        base, conf, collapsed = self._prepare(text)
        out = [base, conf, conf.translate(_LEET), collapsed, collapsed.translate(_LEET)]
        out += [codecs.encode(collapsed, "rot13"), collapsed[::-1]]  # ROT13 ve ters yazı
        return list(dict.fromkeys(out))

    def _sus(self, text: str) -> bool:
        if any(self._re.search(v) for v in self._variants(text)):
            return True
        collapsed = self._prepare(text)[2].translate(_LEET).casefold().translate(_TR_ASCII)
        return any(p in re.sub(r"[\W_]+", "", collapsed) for p in _SQUASHED)

    def is_suspicious(self, text: str) -> bool:
        text = text or ""
        return self._sus(text) or any(
            self._sus(d) for tok, kind in self._encoded(text) if (d := _decode(tok, kind)) is not None
        )

    @staticmethod
    def _encoded(text: str) -> list[tuple[str, str]]:
        return [(m.group(0), "b64") for m in _B64.finditer(text)] + [
            (m.group(0), "hex") for m in _HEX.finditer(text)
        ]

    def neutralize(self, text: str) -> tuple[str, int]:
        """(temizlenmiş metin, kaldırılan/işaretlenen parça sayısı); modele hitap eden parçalar çıkarılır."""
        removed = 0
        text = text or ""
        if _TAGS.search(text) or _BIDI.search(text):
            # Görünmez etiket karakterleri / bidi kontrolleri kendi başına şüphedir (yük ASCII'ye çevrilir).
            removed += 1

        def drop_blocks(m: re.Match[str]) -> str:
            nonlocal removed
            block = m.group(0)
            hit = self._sus(block)
            if hit or block.startswith("<!--") or re.fullmatch(r"</?[a-zA-Z-]+>", block):
                removed += hit
                return REMOVED if hit else ""
            return block

        text = _BLOCK.sub(drop_blocks, text)

        # Hızlı yol: tüm metin (gizleme varyantlarıyla) bir kez taranır; temizse pahalı cümle ve pencere
        # taraması atlanır.
        # Tüm metnin varyantları, cümle ve pencere varyantlarının üst kümesidir, yani sonuç değişmez.
        suspicious = self._sus(text) or any(
            self._sus(d) for tok, kind in self._encoded(text) if (d := _decode(tok, kind)) is not None
        )
        if suspicious:

            def drop_sentence(m: re.Match[str]) -> str:
                nonlocal removed
                s = m.group(0)
                if s != REMOVED and self._sus(s):
                    removed += 1
                    return REMOVED + ("\n" if s.endswith("\n") else " ")
                return s

            text = _SENTENCE.sub(drop_sentence, text)

            # Kodlanmış yük: base64/hex belirteci çözülünce talimat çıkıyorsa belirteç kaldırılır.
            def drop_encoded(kind: str):
                def sub(m: re.Match[str]) -> str:
                    nonlocal removed
                    decoded = _decode(m.group(0), kind)
                    if decoded is not None and self._sus(decoded):
                        removed += 1
                        return REMOVED
                    return m.group(0)

                return sub

            text = _B64.sub(drop_encoded("b64"), text)
            text = _HEX.sub(drop_encoded("hex"), text)

            # Birden çok satıra bölünmüş talimat: ardışık satır pencereleri birlikte taranır.
            lines = text.split("\n")
            if len(lines) <= 600:
                i = 0
                while i < len(lines):
                    hit_k = 0
                    if lines[i].strip() and REMOVED not in lines[i]:
                        for k in range(2, MAX_WINDOW + 1):
                            chunk = lines[i : i + k]
                            if len(chunk) < k or any(REMOVED in c for c in chunk):
                                break
                            if self._sus(" ".join(chunk)):
                                hit_k = k
                                break
                    if hit_k:
                        lines[i : i + hit_k] = [REMOVED]
                        removed += 1
                    i += 1
                text = "\n".join(lines)

        # Yüzlerce boş satır: içeriği görünür alanın dışına itme hilesi
        if _PADDING.search(text):
            text = _PADDING.sub("\n\n", text)
            removed += 1

        return _STRIP_OUT.sub("", text).replace("===", ""), removed


EMAIL = Detector(COMMON_PATTERNS)
DOCUMENT = Detector(COMMON_PATTERNS + DOC_PATTERNS)


def clean_subject(subject: str) -> str:
    """Konu tek satırdır: satır sonları ve ``===`` ayraçları kaldırılır (sınır sahteciliği)."""
    return re.sub(r"\s+", " ", subject.replace("===", " ")).strip()
