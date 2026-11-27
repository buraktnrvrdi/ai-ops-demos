"""PII masking used before sending text to an LLM and before writing logs.

Pattern-based, so it is best-effort: see SECURITY.md for known limits.
"""

from __future__ import annotations

import logging
import re

# IBAN: 2 letters, 2 digits, then 11-30 alphanumerics (spaces allowed between groups)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
# Turkish national ID: 11 digits, first digit non-zero
_TCKN = re.compile(r"(?<!\d)[1-9]\d{10}(?!\d)")
# Phone: optional +country, then 9-12 digits with common separators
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
    # A bare digit run (no "+", separators or leading 0) is more likely an ID than a phone.
    if raw.isdigit() and not raw.startswith("0"):
        return raw
    return "[TELEFON]"


def mask_pii(text: str) -> str:
    """Replace IBAN, e-mail, TCKN-like numbers and phone numbers with placeholders."""
    text = _IBAN.sub("[IBAN]", text)
    text = _EMAIL.sub("[E-POSTA]", text)
    text = _TCKN.sub(lambda m: "[TCKN]" if _is_valid_tckn(m.group(0)) else m.group(0), text)
    text = _PHONE.sub(_phone_repl, text)
    return text


class MaskingFilter(logging.Filter):
    """Logging filter that masks PII in every record's message."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_pii(record.getMessage())
        record.args = ()
        return True
