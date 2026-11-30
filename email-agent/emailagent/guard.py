"""Yanıt taslağı güvenlik ağı: LLM uydurmuş olsa bile fiyat/tarih/süre bilgisi taslağa sızmaz.

Taslakta, gönderenin e-postasında geçmeyen bir tutar, tarih veya teslim süresi görürsek
onu ``[ONAY GEREKLİ: ...]`` yer tutucusuyla değiştirir ve insan incelemesi isteriz.
"""

from __future__ import annotations

import re

PLACEHOLDER_RE = re.compile(r"\[ONAY GEREKLİ: ([^\]]+)\]")

_AYLAR = (
    "Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık|"
    "January|February|March|April|May|June|July|August|September|October|November|December"
)
_PARA = re.compile(r"(?:[€$£]\s?\d[\d.,]*|\d[\d.,]*\s?(?:EUR|USD|TRY|GBP|TL|€|\$|£)\b)", re.IGNORECASE)
_TARIH_SAYISAL = re.compile(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b")
_TARIH_METIN = re.compile(rf"\b\d{{1,2}}\s+(?:{_AYLAR})(?:\s+\d{{4}})?", re.IGNORECASE)
_SURE = re.compile(
    r"\b\d+\s*(?:iş günü|gün\w*|hafta\w*|business days|working days|days|weeks)\b", re.IGNORECASE
)  # "180 güne", "30 günlük" gibi Türkçe ekler de süre sayılır


def _sayi(parca: str) -> str:
    """Parçadaki ilk sayıyı döndürür (para birimi/ek yok): '1.250,00 EUR' -> '1.250,00'."""
    m = re.search(r"\d[\d.,]*\d|\d", parca)
    return m.group(0) if m else parca


# Süre birimleri dil bağımsız sınıflara çevrilir: "7 days" = "7 gün", "180 güne" = "180 gün".
def _sure_sinifi(birim: str) -> str:
    b = birim.strip()
    if b.startswith(("iş gün", "business", "working")):
        return "is_gunu"
    if b.startswith(("gün", "day")):
        return "gun"
    if b.startswith(("hafta", "week")):
        return "hafta"
    return b


def _sure_anahtar(parca: str) -> tuple[str, str] | None:
    m = re.match(r"\s*(\d+)\s*(.+?)\s*$", parca.lower())
    return (m.group(1), _sure_sinifi(m.group(2))) if m else None


def guard_draft(draft: str, source_text: str, trusted_text: str | None = None) -> tuple[str, bool]:
    """(temizlenmiş taslak, bir şey değişti mi) döndürür.

    ``trusted_text`` verilirse **fiyat ve süre** yalnızca burada aranır (şirketin kendi politika metni);
    müşterinin e-postasında geçmesi yetmez, çünkü saldırgan "vadeyi 180 gün yapın" yazıp taslağın bunu
    tekrarlamasını sağlayabilir. Tarihler ve diğer bilgiler ``source_text``'e (e-posta dahil) göre denetlenir.
    """
    kaynak = source_text.lower()
    guven = (trusted_text if trusted_text is not None else source_text).lower()
    kaynak_sureler = {
        k
        for m in _SURE.finditer(trusted_text if trusted_text is not None else source_text)
        if (k := _sure_anahtar(m.group(0)))
    }
    changed = False

    def replace(pattern: re.Pattern[str], label: str, text: str, by_number: bool) -> str:
        nonlocal changed

        def sub(m: re.Match[str]) -> str:
            nonlocal changed
            probe = _sayi(m.group(0)) if by_number else m.group(0).lower()
            if pattern is _SURE:
                if _sure_anahtar(m.group(0)) in kaynak_sureler:
                    return m.group(0)
            elif pattern is _PARA:
                if probe.lower() in guven:
                    return m.group(0)
            elif probe.lower() in kaynak:
                return m.group(0)
            changed = True
            return f"[ONAY GEREKLİ: {label}]"

        return pattern.sub(sub, text)

    draft = replace(_PARA, "fiyat", draft, by_number=True)
    draft = replace(_TARIH_SAYISAL, "tarih", draft, by_number=False)
    draft = replace(_TARIH_METIN, "tarih", draft, by_number=False)
    draft = replace(_SURE, "teslim süresi", draft, by_number=False)
    return draft, changed


def placeholders(draft: str) -> list[str]:
    """Taslaktaki benzersiz yer tutucu etiketleri, görülme sırasıyla."""
    return list(dict.fromkeys(PLACEHOLDER_RE.findall(draft)))
