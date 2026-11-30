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

import re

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


class Detector:
    def __init__(self, patterns: list[str]):
        self._re = re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE | re.DOTALL)

    def is_suspicious(self, text: str) -> bool:
        return bool(self._re.search(text or ""))

    def neutralize(self, text: str) -> tuple[str, int]:
        """(temizlenmiş metin, kaldırılan parça sayısı). Modele hitap eden cümle ve bloklar çıkarılır."""
        removed = 0

        def drop_blocks(m: re.Match[str]) -> str:
            nonlocal removed
            block = m.group(0)
            hit = bool(self._re.search(block))
            if hit or block.startswith("<!--") or re.fullmatch(r"</?[a-zA-Z-]+>", block):
                removed += hit
                return REMOVED if hit else ""
            return block

        text = _BLOCK.sub(drop_blocks, text or "")

        def drop_sentence(m: re.Match[str]) -> str:
            nonlocal removed
            s = m.group(0)
            if s != REMOVED and self._re.search(s):
                removed += 1
                return REMOVED + ("\n" if s.endswith("\n") else " ")
            return s

        return _SENTENCE.sub(drop_sentence, text).replace("===", ""), removed


EMAIL = Detector(COMMON_PATTERNS)
DOCUMENT = Detector(COMMON_PATTERNS + DOC_PATTERNS)


def clean_subject(subject: str) -> str:
    """Konu tek satırdır: satır sonları ve ``===`` ayraçları kaldırılır (sınır sahteciliği)."""
    return re.sub(r"\s+", " ", subject.replace("===", " ")).strip()
