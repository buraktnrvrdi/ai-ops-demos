"""Fiyat geçmişi uyarısı ve satın alma siparişiyle fatura karşılaştırması."""

import io
import re
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from docproc import orders
from docproc.app import create_app
from docproc.settings import Settings

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
OIL, OLIVE = "Natürel Sızma Zeytinyağı 5 lt", "Gemlik Siyah Zeytin"


class NoLLM:
    name = "mock"

    def complete(self, **kw):
        raise AssertionError("LLM çağrılmamalı")


def invoice(number: str, lines: list[tuple[str, float, str, float]], date="2026-12-01", order_ref=None,
            seller=("Ege Zeytin Ürünleri San. Ltd. Şti.", "1234567890"), currency="TRY") -> bytes:  # fmt: skip
    """Tutarları tutarlı, KDV %20 sentetik e-Fatura. lines: (ürün, miktar, birim kodu, birim fiyat)."""
    body, sub = [], 0.0
    for i, (name, qty, unit, price) in enumerate(lines, 1):
        amount = round(qty * price, 2)
        sub += amount
        body.append(
            f"""<cac:InvoiceLine><cbc:ID>{i}</cbc:ID>
  <cbc:InvoicedQuantity unitCode="{unit}">{qty}</cbc:InvoicedQuantity>
  <cbc:LineExtensionAmount currencyID="{currency}">{amount:.2f}</cbc:LineExtensionAmount>
  <cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{amount * 0.2:.2f}</cbc:TaxAmount>
    <cac:TaxSubtotal><cbc:TaxableAmount currencyID="{currency}">{amount:.2f}</cbc:TaxableAmount>
    <cbc:TaxAmount currencyID="{currency}">{amount * 0.2:.2f}</cbc:TaxAmount><cbc:Percent>20</cbc:Percent>
    </cac:TaxSubtotal></cac:TaxTotal>
  <cac:Item><cbc:Name>{name}</cbc:Name></cac:Item>
  <cac:Price><cbc:PriceAmount currencyID="{currency}">{price:.2f}</cbc:PriceAmount></cac:Price>
</cac:InvoiceLine>"""
        )
    vat = round(sub * 0.2, 2)
    ref = f"<cac:OrderReference><cbc:ID>{order_ref}</cbc:ID><cbc:IssueDate>{date}</cbc:IssueDate></cac:OrderReference>" if order_ref else ""  # fmt: skip
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
 xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
 xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2">
<cbc:ProfileID>TICARIFATURA</cbc:ProfileID><cbc:ID>{number}</cbc:ID>
<cbc:UUID>00000000-0000-0000-0000-{abs(hash(number)) % 10**12:012d}</cbc:UUID>
<cbc:IssueDate>{date}</cbc:IssueDate><cbc:InvoiceTypeCode>SATIS</cbc:InvoiceTypeCode>
<cbc:DocumentCurrencyCode>{currency}</cbc:DocumentCurrencyCode>{ref}
<cac:AccountingSupplierParty><cac:Party>
  <cac:PartyIdentification><cbc:ID schemeID="VKN">{seller[1]}</cbc:ID></cac:PartyIdentification>
  <cac:PartyName><cbc:Name>{seller[0]}</cbc:Name></cac:PartyName></cac:Party></cac:AccountingSupplierParty>
<cac:AccountingCustomerParty><cac:Party>
  <cac:PartyIdentification><cbc:ID schemeID="VKN">9876543210</cbc:ID></cac:PartyIdentification>
  <cac:PartyName><cbc:Name>Marmara Gıda İthalat A.Ş.</cbc:Name></cac:PartyName></cac:Party></cac:AccountingCustomerParty>
<cac:TaxTotal><cbc:TaxAmount currencyID="{currency}">{vat:.2f}</cbc:TaxAmount></cac:TaxTotal>
<cac:LegalMonetaryTotal>
  <cbc:LineExtensionAmount currencyID="{currency}">{sub:.2f}</cbc:LineExtensionAmount>
  <cbc:TaxExclusiveAmount currencyID="{currency}">{sub:.2f}</cbc:TaxExclusiveAmount>
  <cbc:TaxInclusiveAmount currencyID="{currency}">{sub + vat:.2f}</cbc:TaxInclusiveAmount>
  <cbc:PayableAmount currencyID="{currency}">{sub + vat:.2f}</cbc:PayableAmount>
</cac:LegalMonetaryTotal>
{"".join(body)}
</Invoice>""".encode()


@pytest.fixture
def client(tmp_path):
    s = Settings(f"sqlite:///{tmp_path / 'o.db'}", tmp_path / "u", TOKEN)
    c = TestClient(create_app(s, llm=NoLLM()), follow_redirects=False)
    c.post("/login", data={"token": TOKEN})
    return c


def upload(client, data: bytes) -> dict:
    r = client.post("/documents", files={"file": ("f.xml", data, "application/xml")}, headers=AUTH)
    assert r.status_code == 201, r.text
    return r.json()


def codes(d: dict) -> set[str]:
    return {i["code"] for i in d["issues"]}


def import_orders(client, csv_text: str, name="siparis.csv") -> str:
    r = client.post("/siparisler/ice-aktar", files={"file": (name, csv_text.encode("utf-8-sig"), "text/csv")})
    assert r.status_code == 303
    return r.headers["location"]


ORDER_CSV = (
    "Sipariş No;Sipariş Tarihi;Tedarikçi;VKN;Ürün;Miktar;Birim;Birim Fiyat;Para Birimi\n"
    f"PO-1;01.11.2026;Ege Zeytin Ürünleri San. Ltd. Şti.;1234567890;{OIL};100;adet;450,00;TRY\n"
    f"PO-1;01.11.2026;Ege Zeytin Ürünleri San. Ltd. Şti.;1234567890;{OLIVE};200;kg;120,00;TRY\n"
)


# -- fiyat geçmişi ---------------------------------------------------------------------------------------------
def test_price_increase_over_threshold_goes_to_review(client):
    assert upload(client, invoice("F1", [(OIL, 10, "C62", 450)]))["status"] == "auto_approved"
    d = upload(client, invoice("F2", [(OIL, 10, "C62", 520)], date="2026-12-10"))
    assert d["status"] == "pending_review" and codes(d) == {"price_increase"}
    msg = d["issues"][0]["message"]
    assert "+%15,6" in msg and "450,00 TRY" in msg and "520,00 TRY" in msg and "#1 F1, 01.12.2026" in msg


def test_small_increase_drop_and_other_supplier_are_fine(client):
    upload(client, invoice("F1", [(OIL, 10, "C62", 450)]))
    assert upload(client, invoice("F2", [(OIL, 10, "C62", 480)]))["status"] == "auto_approved"  # +%6,7
    assert upload(client, invoice("F3", [(OIL, 10, "C62", 300)]))["status"] == "auto_approved"  # düşüş
    other = invoice("F4", [(OIL, 10, "C62", 900)], seller=("Başka Yağ A.Ş.", "5555555555"))
    assert upload(client, other)["status"] == "auto_approved"


def test_price_compares_with_the_latest_invoice_and_tolerates_spelling(client):
    upload(client, invoice("F1", [(OIL, 10, "C62", 400)], date="2026-10-01"))
    upload(client, invoice("F2", [(OIL, 10, "C62", 430)], date="2026-11-01"))  # +%7,5: sorun yok
    d = upload(client, invoice("F3", [("NATUREL SIZMA ZEYTINYAGI 5LT", 10, "C62", 470)], date="2026-12-01"))
    assert d["status"] == "auto_approved"  # son fiyat 430: +%9,3


def test_price_alert_can_be_turned_off(tmp_path):
    s = replace(Settings(f"sqlite:///{tmp_path / 'p.db'}", tmp_path / "u", TOKEN), price_alert_pct=0)
    c = TestClient(create_app(s, llm=NoLLM()))
    upload(c, invoice("F1", [(OIL, 10, "C62", 100)]))
    assert upload(c, invoice("F2", [(OIL, 10, "C62", 200)]))["status"] == "auto_approved"


# -- sipariş ---------------------------------------------------------------------------------------------------
def test_invoice_matching_its_order_is_auto_approved_and_linked(client):
    assert "1+sipari%C5%9F" in import_orders(client, ORDER_CSV)
    d = upload(client, invoice("F1", [(OIL, 100, "C62", 450), (OLIVE, 200, "KGM", 120)]))
    assert d["status"] == "auto_approved", d["issues"]
    html = client.get(f"/ui/documents/{d['id']}").text
    assert "PO-1" in html
    page = client.get("/siparisler").text
    assert "Tamamlandı" in page and f'href="/ui/documents/{d["id"]}"' in page


def test_order_price_quantity_and_extra_item_are_caught(client):
    import_orders(client, ORDER_CSV)
    d = upload(
        client, invoice("F1", [(OIL, 120, "C62", 480), (OLIVE, 200, "KGM", 120), ("Kekik", 5, "KGM", 300)])
    )
    assert d["status"] == "pending_review"
    assert codes(d) == {"order_price_mismatch", "order_qty_exceeded", "order_item_missing"}
    msgs = " ".join(i["message"] for i in d["issues"])
    assert (
        "Sipariş PO-1" in msgs and "450,00 TRY" in msgs and "480,00 TRY" in msgs and "20 adet fazla" in msgs
    )


def test_partial_invoices_add_up_against_the_order(client):
    import_orders(client, ORDER_CSV)
    assert upload(client, invoice("F1", [(OIL, 60, "C62", 450)]))["status"] == "auto_approved"
    assert "Kısmen faturalandı" in client.get("/siparisler").text
    d = upload(client, invoice("F2", [(OIL, 60, "C62", 450)]))
    assert codes(d) == {"order_qty_exceeded"} and "daha önce faturalanan 60 adet" in d["issues"][0]["message"]


def test_order_status_counts_only_approved_invoices(client):
    import_orders(client, ORDER_CSV)
    d = upload(client, invoice("F1", [(OIL, 100, "C62", 470), (OLIVE, 200, "KGM", 120)]))
    assert d["status"] == "pending_review"
    page = client.get("/siparisler").text
    assert "Açık" in page and "Tamamlandı" not in page and "(incelemede)" in page
    client.post(f"/ui/documents/{d['id']}/approve")
    assert "Tamamlandı" in client.get("/siparisler").text


def test_order_reference_in_the_einvoice_is_used(client):
    import_orders(client, ORDER_CSV)
    d = upload(client, invoice("F1", [(OIL, 100, "C62", 450)], order_ref="PO-1"))
    assert d["status"] == "auto_approved"
    d = upload(client, invoice("F2", [(OIL, 1, "C62", 450)], order_ref="PO-404"))
    assert codes(d) == {"order_not_found"}


def test_supplier_with_orders_but_no_matching_items_is_flagged(client):
    import_orders(client, ORDER_CSV)
    d = upload(client, invoice("F1", [("Defne yaprağı", 5, "KGM", 80)]))
    assert codes(d) == {"order_unmatched"}


def test_suppliers_without_orders_are_unaffected(client):
    import_orders(client, ORDER_CSV)
    other = invoice("F1", [("Defne yaprağı", 5, "KGM", 80)], seller=("Başka Baharat Ltd.", "5555555555"))
    assert upload(client, other)["status"] == "auto_approved"


def test_order_import_from_excel_with_erp_style_headers(client):
    wb = Workbook()
    ws = wb.active
    ws.append(["PO No", "Cari Unvan", "Stok Adı", "Miktar", "Birim Fiyat", "Döviz"])
    ws.append([4711, "Ege Zeytin Ürünleri", OIL, 10, 450.0, "TRY"])
    buf = io.BytesIO()
    wb.save(buf)
    r = client.post(
        "/siparisler/ice-aktar", files={"file": ("po.xlsx", buf.getvalue(), "application/octet-stream")}
    )
    assert r.status_code == 303 and "error" not in r.headers["location"]
    assert upload(client, invoice("F1", [(OIL, 10, "C62", 450)]))["status"] == "auto_approved"
    assert "4711" in client.get("/siparisler").text


def test_order_import_reports_problems(client):
    loc = import_orders(client, "Ürün;Miktar\nX;1\n")
    assert "error=" in loc and "Sipari%C5%9F+No" in loc
    import_orders(client, ORDER_CSV)
    loc = import_orders(client, ORDER_CSV + "PO-2;;;;Y;abc;;;\n")
    assert "0+sipari%C5%9F" in loc and "PO-1" in loc and "say%C4%B1+okunamad%C4%B1" in loc


def test_deleting_an_order_keeps_invoices(client):
    import_orders(client, ORDER_CSV)
    d = upload(client, invoice("F1", [(OIL, 100, "C62", 450)]))
    oid = re.search(r"/siparisler/(\d+)/sil", client.get("/siparisler").text).group(1)
    assert client.post(f"/siparisler/{oid}/sil").status_code == 303
    assert "Henüz sipariş yok" in client.get("/siparisler").text
    assert client.get(f"/documents/{d['id']}", headers=AUTH).status_code == 200


def test_sample_file_and_number_parsing():
    assert orders._number("1.234,50") == 1234.5 and orders._number("1,234.50") == 1234.5
    assert orders._number("450,00") == 450.0 and orders._date("01.11.2026") == "2026-11-01"
    with pytest.raises(orders.OrderError):
        orders._date("31.31.2026")


def test_sample_csv_download(client):
    r = client.get("/siparisler/ornek.csv")
    assert r.status_code == 200 and r.content.decode("utf-8-sig").startswith("Sipariş No;")
