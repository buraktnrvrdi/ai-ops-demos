"""LLM'e göndermeden önce ve log yazarken kullanılan kişisel veri (PII) maskeleme.

Desen tabanlıdır, dolayısıyla en iyi çabayla çalışır: bilinen sınırlar için SECURITY.md'ye bakın.
"""

from __future__ import annotations

import logging
import re

# IBAN: 2 harf, 2 rakam, ardından 11-30 alfanümerik karakter (gruplar arası boşluk olabilir)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# T.C. kimlik no: 11 hane, ilk hane sıfır değil
_TCKN = re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)")
# Telefon: isteğe bağlı +ülke kodu, ardından yaygın ayraçlarla 9-12 hane
_PHONE = re.compile(r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?){2,4}\d{2,4}(?!\w)")


def _is_valid_tckn(s: str) -> bool:
    d = [int(c) for c in s]
    if len(d) != 11 or d[0] == 0:
        return False
    if ((sum(d[0:9:2]) * 7) - sum(d[1:8:2])) % 10 != d[9]:
        return False
    return sum(d[:10]) % 10 == d[10]


def _phone_repl(m: re.Match) -> str:
    raw = m.group(0)
    digits = re.sub(r"\D", "", raw)
    if not 9 <= len(digits) <= 13:
        return raw
    # Ayraçsız, "+" veya baştaki 0 içermeyen düz bir rakam dizisi telefondan çok numara/kimlik gibidir.
    if raw.isdigit() and not raw.startswith("0"):
        return raw
    return "[TELEFON]"


def mask_pii_counted(text: str) -> tuple[str, dict[str, int]]:
    """:func:`mask_pii` gibi çalışır; ayrıca her türden kaç öğenin maskelendiğini döndürür."""
    masked = mask_pii(text)
    counts = {}
    for token in ("IBAN", "E-POSTA", "TCKN", "TELEFON"):
        n = masked.count(f"[{token}]") - text.count(f"[{token}]")
        if n > 0:
            counts[token] = n
    return masked, counts


def mask_pii(text: str) -> str:
    """IBAN, e-posta, TCKN benzeri numara ve telefonları yer tutucularla değiştirir."""
    text = _IBAN.sub("[IBAN]", text)
    text = _EMAIL.sub("[E-POSTA]", text)
    text = _TCKN.sub(lambda m: "[TCKN]" if _is_valid_tckn(m.group(0)) else m.group(0), text)
    text = _PHONE.sub(_phone_repl, text)
    return text


class MaskingFilter(logging.Filter):
    """Her log kaydının mesajındaki kişisel verileri maskeleyen log filtresi."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_pii(record.getMessage())
        record.args = ()
        return True
