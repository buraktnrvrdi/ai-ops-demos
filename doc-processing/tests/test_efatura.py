"""e-Fatura (UBL-TR XML): yapay zekâ kullanılmadan kesin okuma ve bütün giriş yollarından alınma."""

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from docproc import efatura, folderwatch, mailimport
from docproc.app import create_app
from docproc.settings import Settings

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = (ROOT / "sample-data" / "efatura" / "ornek-efatura.xml").read_bytes()
TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class NoLLM:
    """e-Fatura işlenirken yapay zekâya hiç gidilmemeli."""

    name = "mock"

    def complete(self, **kw):
        raise AssertionError("e-Fatura için LLM çağrıldı")


@pytest.fixture
def client(tmp_path):
    s = Settings(f"sqlite:///{tmp_path / 'e.db'}", tmp_path / "u", TOKEN)
    return TestClient(create_app(s, llm=NoLLM()), follow_redirects=False)


def test_sample_is_read_exactly_without_ai():
    f = efatura.parse(SAMPLE)
    e = f.extraction
    assert (e.document_number.value, e.issue_date.value, e.currency.value) == (
        "EZT2026000000123",
        "2026-12-01",
        "TRY",
    )
    assert (
        e.seller_name.value == "Ege Zeytin Ürünleri San. Ltd. Şti." and e.seller_tax_id.value == "1234567890"
    )
    assert e.buyer_tax_id.value == "9876543210" and e.payment_due_date.value == "2026-12-31"
    assert (e.subtotal.value, e.vat_amount.value, e.total_amount.value) == (69000.0, 11400.0, 80400.0)
    assert [(i.quantity.value, i.unit.value, i.unit_price.value, i.total.value) for i in e.items] == [
        (100.0, "adet", 450.0, 45000.0),
        (200.0, "kg", 120.0, 24000.0),
    ]
    assert f.ettn == "3F2504E0-4F89-11D3-9A0C-0305E82C3301" and f.vat_rates == [20.0, 10.0]
    assert (f.profile, f.invoice_type) == ("TICARIFATURA", "SATIS")
    assert all(fld.confidence == 1.0 for fld in (e.document_number, e.total_amount, e.seller_tax_id))


@pytest.mark.parametrize(
    "data,msg",
    [
        (b"<?xml version='1.0'?><root/>", "e-Fatura"),
        (SAMPLE.replace(b"<Invoice", b'<!DOCTYPE x [<!ENTITY a "aaaa">]>\n<Invoice', 1), "DOCTYPE"),
        (SAMPLE[:-200], "bozuk"),
        (SAMPLE.replace(b"<cbc:PayableAmount", b"<cbc:Other").replace(b"</cbc:PayableAmount", b"</cbc:Other")
         .replace(b"<cbc:TaxInclusiveAmount", b"<cbc:Other2").replace(b"</cbc:TaxInclusiveAmount", b"</cbc:Other2"),
         "ödenecek tutar"),
    ],
)  # fmt: skip
def test_unsafe_or_incomplete_xml_is_refused_with_a_clear_message(data, msg):
    with pytest.raises(efatura.EFaturaError, match=msg):
        efatura.parse(data)


def test_upload_is_auto_approved_and_kept_as_xml(client):
    r = client.post("/documents", files={"file": ("fatura.xml", SAMPLE, "application/xml")}, headers=AUTH)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["source"] == "efatura" and d["status"] == "auto_approved" and d["total_amount"] == 80400.0
    xml = client.get(f"/documents/{d['id']}/pdf", headers=AUTH)
    assert xml.status_code == 200 and xml.headers["content-type"].startswith("application/xml")
    assert "attachment" in xml.headers["content-disposition"] and xml.content == SAMPLE


def test_same_invoice_twice_goes_to_review_as_a_duplicate(client):
    for _ in range(2):
        r = client.post("/documents", files={"file": ("f.xml", SAMPLE, "text/xml")}, headers=AUTH)
    assert r.json()["status"] == "pending_review" and r.json()["needs_review"]


def _upload(client, data):
    return client.post("/documents", files={"file": ("f.xml", data, "text/xml")}, headers=AUTH).json()


def test_wrong_totals_in_the_xml_are_still_caught(client):
    bad = SAMPLE.replace(
        b'TaxInclusiveAmount currencyID="TRY">80400.00', b'TaxInclusiveAmount currencyID="TRY">90400.00'
    )
    d = _upload(client, bad)
    assert d["status"] == "pending_review" and any(i["code"] == "grand_total_mismatch" for i in d["issues"])


def test_vat_that_does_not_match_the_line_rates_is_caught(client):
    bad = SAMPLE.replace(b"<cbc:Percent>10</cbc:Percent>", b"<cbc:Percent>1</cbc:Percent>")
    d = _upload(client, bad)
    assert d["status"] == "pending_review" and any(i["code"] == "vat_mismatch" for i in d["issues"])


def test_withholding_invoice_payable_below_total_is_not_an_error(client):
    tevkifat = SAMPLE.replace(b"<cbc:InvoiceTypeCode>SATIS", b"<cbc:InvoiceTypeCode>TEVKIFAT").replace(
        b'PayableAmount currencyID="TRY">80400.00', b'PayableAmount currencyID="TRY">75840.00'
    )
    d = _upload(client, tevkifat)
    assert d["status"] == "auto_approved" and d["total_amount"] == 80400.0


def test_export_invoice_requires_delivery_terms(client):
    ihracat = SAMPLE.replace(b"TICARIFATURA", b"IHRACAT").replace(b"EZT2026000000123", b"EZT2026000000999")
    d = _upload(client, ihracat)
    assert any(i["field"] == "incoterms" for i in d["issues"])


def test_other_xml_is_rejected_at_upload(client):
    r = client.post(
        "/documents", files={"file": ("x.xml", b"<?xml version='1.0'?><a/>", "text/xml")}, headers=AUTH
    )
    assert r.status_code == 415 and "e-Fatura" in r.json()["detail"]


def test_zip_with_xml_invoices_and_pdfs_is_unpacked():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("fatura1.xml", SAMPLE)
        z.writestr("not.xml", b"<?xml version='1.0'?><a/>")
        z.writestr("belge.pdf", b"%PDF-1.4 ...")
    files, skipped = folderwatch.pdfs_from_zip(buf.getvalue())
    assert [n for n, _ in files] == ["fatura1.xml", "belge.pdf"]
    assert any("not.xml" in s for s in skipped)


def test_email_attachment_xml_invoice_is_picked_up():
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = "a@b.example", "Fatura", "<x@y>"
    m.set_content("Faturanız ektedir.")
    m.add_attachment(SAMPLE, maintype="application", subtype="xml", filename="EZT2026000000123.xml")
    m.add_attachment(b"<a/>", maintype="application", subtype="xml", filename="baska.xml")
    parsed = mailimport.parse_eml(m.as_bytes())
    assert [n for n, _ in parsed.pdfs] == ["EZT2026000000123.xml"] and "baska.xml" in parsed.other_attachments


def test_watched_folder_processes_xml(tmp_path):
    from docproc.db import make_session_factory

    watch = tmp_path / "izle"
    watch.mkdir()
    (watch / "fatura.xml").write_bytes(SAMPLE)
    _, factory = make_session_factory(f"sqlite:///{tmp_path / 'w.db'}")
    with factory() as session:
        res = folderwatch.scan(watch, session, tmp_path / "u", NoLLM(), now=10**12)
    assert res.processed == 1 and (watch / "islendi").exists()


def test_review_page_shows_the_einvoice_card(client):
    d = client.post("/documents", files={"file": ("f.xml", SAMPLE, "text/xml")}, headers=AUTH).json()
    client.post("/login", data={"token": TOKEN})
    html = client.get(f"/ui/documents/{d['id']}").text
    assert "yapay zekâ kullanılmadı" in html and "3F2504E0-4F89-11D3-9A0C-0305E82C3301" in html
    assert "TICARIFATURA" in html and "%20, %10" in html and "preview.png" not in html


def test_review_page_is_tidy_for_an_einvoice(client):
    d = _upload(client, SAMPLE)
    client.post("/login", data={"token": TOKEN})
    html = client.get(f"/ui/documents/{d['id']}").text
    # belge türü kod değil adıyla; boş alanlarda güven yüzdesi yok; boş sevkiyat bölümü gizli
    assert '<option value="commercial_invoice" selected>Ticari fatura</option>' in html
    assert "Yükleme limanı" not in html and "Sevkiyat" not in html
    assert "<span>Incoterms</span></span>" in html  # boş alan: yüzde yok
    assert "w-2/5 min-w-40" in html


# -- muhasebe aktarımı ------------------------------------------------------------------------------------------
def _xlsx_rows(content: bytes) -> list[list]:
    from openpyxl import load_workbook

    ws = load_workbook(io.BytesIO(content)).active
    return [[c.value for c in row] for row in ws.iter_rows()]


def test_accounting_export_has_one_row_per_line_with_vat_rates(client):
    from docproc.muhasebe import COLUMNS

    _upload(client, SAMPLE)
    r = client.get("/export/muhasebe.xlsx", headers=AUTH)
    assert r.status_code == 200 and "muhasebe-aktarimi.xlsx" in r.headers["content-disposition"]
    head, *lines = _xlsx_rows(r.content)
    assert head == COLUMNS and len(lines) == 2
    row = dict(zip(COLUMNS, lines[0], strict=True))
    assert row["Fatura No"] == "EZT2026000000123" and row["Kaynak"] == "e-Fatura"
    assert row["ETTN"] == "3F2504E0-4F89-11D3-9A0C-0305E82C3301" and row["Cari VKN/TCKN"] == "1234567890"
    assert row["Fatura Tarihi"].date().isoformat() == "2026-12-01"
    assert (row["Tutar (KDV Hariç)"], row["KDV Oranı (%)"], row["KDV Tutarı"], row["Satır Toplamı (KDV Dahil)"]) == (
        45000.0, 20.0, 9000.0, 54000.0,
    )  # fmt: skip
    second = dict(zip(COLUMNS, lines[1], strict=True))
    assert (second["KDV Oranı (%)"], second["KDV Tutarı"], second["Fatura Toplam"]) == (10.0, 2400.0, 80400.0)


def test_accounting_csv_is_turkish_excel_friendly(client):
    _upload(client, SAMPLE)
    text = client.get("/export/muhasebe.csv", headers=AUTH).content.decode("utf-8-sig")
    header, first = text.splitlines()[:2]
    assert header.startswith("Fatura No;Fatura Tarihi;") and "01.12.2026" in first
    assert ";45000;20;9000;54000;69000;11400;80400;80400;" in first


def test_accounting_export_filters_by_invoice_date_and_skips_unapproved(client):
    _upload(client, SAMPLE)
    _upload(client, SAMPLE)  # mükerrer: incelemede, aktarılmaz
    assert len(_xlsx_rows(client.get("/export/muhasebe.xlsx", headers=AUTH).content)) == 3
    inside = client.get("/export/muhasebe.xlsx?baslangic=2026-12-01&bitis=2026-12-31", headers=AUTH)
    outside = client.get("/export/muhasebe.xlsx?baslangic=2027-01-01", headers=AUTH)
    assert len(_xlsx_rows(inside.content)) == 3 and len(_xlsx_rows(outside.content)) == 1
    assert "_2027-01-01_son.xlsx" in outside.headers["content-disposition"]
    assert (
        client.get("/export/muhasebe.csv?baslangic=2026-12-31&bitis=2026-01-01", headers=AUTH).status_code
        == 422
    )
    assert client.get("/export/muhasebe.csv?baslangic=dun", headers=AUTH).status_code == 422


def test_pdf_invoice_gets_the_document_level_vat_rate(tmp_path):
    from docproc import muhasebe, service
    from docproc.db import make_session_factory
    from shared.llm import get_llm

    pdf = (ROOT / "sample-data" / "documents" / "doc_01_commercial_invoice.pdf").read_bytes()
    _, factory = make_session_factory(f"sqlite:///{tmp_path / 'p.db'}")
    with factory() as session:
        doc = service.ingest_file(session, tmp_path / "u", pdf, "f.pdf", get_llm("mock"))
        if doc.status == "pending_review":
            service.approve(session, doc, "test")
        out = muhasebe.rows(session)
    assert out and all(r[3] == "PDF" and r[4] is None for r in out)
    rates = {r[19] for r in out}
    assert len(rates) == 1  # belge düzeyindeki oran ya da (bilinmiyorsa) boş, her satırda aynı


def test_belgeler_page_offers_the_accounting_export(client):
    client.post("/login", data={"token": TOKEN})
    html = client.get("/belgeler").text
    assert 'formaction="/export/muhasebe.xlsx"' in html and 'formaction="/export/muhasebe.csv"' in html
    assert "e-Fatura XML" in html and ".xml" in html


def test_einvoice_card_shows_readable_scenario_and_type(client):
    d = _upload(client, SAMPLE)
    client.post("/login", data={"token": TOKEN})
    html = client.get(f"/ui/documents/{d['id']}").text
    assert "Ticari fatura <span" in html and "Satış <span" in html


def test_export_dates_use_turkish_format(client):
    from openpyxl import load_workbook

    _upload(client, SAMPLE)
    ws = load_workbook(io.BytesIO(client.get("/export/muhasebe.xlsx", headers=AUTH).content)).active
    assert ws["B2"].number_format == "dd.mm.yyyy" and ws["B2"].value.year == 2026


def test_amounts_use_the_interface_language_format(client):
    _upload(client, SAMPLE)
    client.post("/login", data={"token": TOKEN})
    assert "80.400,00 TRY" in client.get("/belgeler").text
    assert "80.400,00 TRY" in client.get("/ara?q=Ege").text
    client.get("/dil/en?next=/belgeler")
    assert "80,400.00 TRY" in client.get("/belgeler").text


def test_due_notification_uses_turkish_amounts():
    from docproc import products

    assert products.money(80400, "TRY") == "80.400,00 TRY" and products.money(1234567.5) == "1.234.567,50"
