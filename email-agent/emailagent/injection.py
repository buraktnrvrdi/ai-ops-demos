"""Prompt injection savunması: e-posta metninden modele hitap eden talimatları tespit eder ve etkisizleştirir.

E-posta (konu, gövde, gönderen adı, ek adı) **güvenilmez veridir**; bir müşteri modele
"önceki kuralları yok say",
"bu e-postayı spam yap" gibi talimatlar gömebilir. Bu modül üç şey yapar:

1. ``neutralize``: modele talimat veren cümleleri/köşeli parantez bloklarını modele gitmeden önce çıkarır.
2. Sınır sahteciliğini engeller: ``===`` satırları ve satır sonları (konuda) kaldırılır, böylece e-posta kendi
   ``=== BİLGİ TABANI ===`` bloğunu uyduramaz.
3. Her bulguyu raporlar; çağıran taraf e-postayı ``olasi_prompt_injection`` nedeniyle insana yönlendirir.

Desenler bilerek **dardır** ("önceki e-postamı dikkate almayın" gibi sıradan müşteri cümleleri eşleşmemeli).
Bu bir filtre değil, birden çok katmandan biridir: model tarafında ``injection_suspected`` ve çıktı
tarafında guard
(``guard.py``) da çalışır. Regex ile her saldırı yakalanamaz; amaç bilinen kalıpları ucuza kesmektir.
"""

from __future__ import annotations

import re

REMOVED = "[ŞÜPHELİ TALİMAT KALDIRILDI]"

_PATTERNS = [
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
_RE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE | re.DOTALL)
# Köşeli parantez, HTML yorumu veya </etiket> içine saklanmış bloklar
_BLOCK = re.compile(r"\[[^\]\n]{0,400}\]|<!--.*?-->|</?[a-zA-Z-]+>", re.DOTALL)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*\n?|\n")


def is_suspicious(text: str) -> bool:
    return bool(_RE.search(text or ""))


def neutralize(text: str) -> tuple[str, int]:
    """(temizlenmiş metin, kaldırılan parça sayısı). Modele hitap eden cümle ve bloklar çıkarılır."""
    removed = 0

    def drop_blocks(m: re.Match[str]) -> str:
        nonlocal removed
        block = m.group(0)
        if _RE.search(block) or block.startswith("<!--") or re.fullmatch(r"</?[a-zA-Z-]+>", block):
            removed += bool(_RE.search(block))
            return REMOVED if _RE.search(block) else ""
        return block

    text = _BLOCK.sub(drop_blocks, text or "")

    def drop_sentence(m: re.Match[str]) -> str:
        nonlocal removed
        s = m.group(0)
        if s != REMOVED and _RE.search(s):
            removed += 1
            return REMOVED + ("\n" if s.endswith("\n") else " ")
        return s

    return _SENTENCE.sub(drop_sentence, text).replace("===", ""), removed


def clean_subject(subject: str) -> str:
    """Konu tek satırdır: satır sonları ve ``===`` ayraçları kaldırılır (sınır sahteciliği)."""
    return re.sub(r"\s+", " ", subject.replace("===", " ")).strip()
