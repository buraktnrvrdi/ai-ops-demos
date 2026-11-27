import logging

from shared.masking import MaskingFilter, mask_pii, mask_pii_counted


def test_masks_iban():
    out = mask_pii("Ödeme: TR33 0006 1005 1978 6457 8413 26 hesabına")
    assert "[IBAN]" in out and "TR33" not in out


def test_masks_german_iban_without_spaces():
    assert mask_pii("DE89370400440532013000") == "[IBAN]"


def test_masks_email():
    assert mask_pii("yaz: ali.veli@example.com") == "yaz: [E-POSTA]"


def test_masks_valid_tckn():
    assert mask_pii("TC: 10000000146") == "TC: [TCKN]"


def test_keeps_invalid_eleven_digit_number():
    assert mask_pii("Sipariş 12345678901") == "Sipariş 12345678901"


def test_masks_turkish_phone():
    assert "[TELEFON]" in mask_pii("Tel: +90 532 123 45 67")


def test_keeps_short_numbers_and_order_ids():
    text = "Sipariş SO-2026-0042, 120 koli, 15.03.2026"
    assert mask_pii(text) == text


def test_logging_filter_masks_args(caplog):
    logger = logging.getLogger("mask-test")
    logger.addFilter(MaskingFilter())
    with caplog.at_level(logging.INFO, logger="mask-test"):
        logger.info("from %s", "ali@example.com")
    assert "ali@example.com" not in caplog.text


def test_counted_masking_reports_what_was_masked():
    text, counts = mask_pii_counted(
        "a@b.example IBAN DE89370400440532013000 tel +90 532 123 45 67 TC 10000000146"
    )
    assert counts == {"IBAN": 1, "E-POSTA": 1, "TCKN": 1, "TELEFON": 1}
    assert "10000000146" not in text


def test_counted_masking_of_clean_text_is_empty():
    assert mask_pii_counted("Sipariş SO-2026-0042, 120 koli") == (
        "Sipariş SO-2026-0042, 120 koli",
        {},
    )
