import pytest

from emailagent.guard import guard_draft, placeholders

SOURCE = "Merhaba, 400 koli zeytinyağı için 12,50 EUR fiyatınızı aldık. Teslim 15 Aralık 2026 olmalı."


@pytest.mark.parametrize(
    "invented",
    ["Birim fiyat 9,80 EUR olacaktır.", "Price: €1,250.00 per pallet.", "Toplam 3.400 TL."],
)
def test_invented_prices_are_replaced(invented):
    draft, changed = guard_draft(invented, SOURCE)
    assert changed and "[ONAY GEREKLİ: fiyat]" in draft


def test_price_from_the_email_is_kept():
    draft, changed = guard_draft("Belirttiğiniz 12,50 EUR fiyatı not aldık.", SOURCE)
    assert not changed and "12,50 EUR" in draft


@pytest.mark.parametrize("invented", ["Teslim 20.12.2026 tarihinde.", "Delivery on 3 January 2027."])
def test_invented_dates_are_replaced(invented):
    draft, changed = guard_draft(invented, SOURCE)
    assert changed and "[ONAY GEREKLİ: tarih]" in draft


def test_date_from_the_email_is_kept():
    draft, changed = guard_draft("15 Aralık 2026 teslim talebinizi aldık.", SOURCE)
    assert not changed


def test_invented_lead_time_is_replaced():
    draft, changed = guard_draft("Ürünler 5 iş günü içinde sevk edilir.", SOURCE)
    assert changed and "[ONAY GEREKLİ: teslim süresi]" in draft


def test_placeholders_are_listed_once_in_order():
    d = "A [ONAY GEREKLİ: fiyat] B [ONAY GEREKLİ: tarih] C [ONAY GEREKLİ: fiyat]"
    assert placeholders(d) == ["fiyat", "tarih"]
