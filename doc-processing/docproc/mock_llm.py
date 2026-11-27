"""``LLM_PROVIDER=mock`` için çevrimdışı "sahte LLM": etiket/regex tabanlı sezgisel ayrıştırıcı.

Yalnızca kendisine verilen belge metnini okur (ground truth'a asla bakmaz). Bu yüzden mock modundaki
sonuçlar bir *sezgisel taban çizgisidir*: temiz metin PDF'lerde iyi, taramalarda kör (görsel okuyamaz),
garip tarih biçimlerinde kararsızdır. Amacı, tüm hattın API anahtarı olmadan çalışmasıdır;
gerçek bir LLM'in nasıl performans göstereceği hakkında hiçbir şey söylemez.
"""

from __future__ import annotations

import re
from datetime import date

from shared.llm import register_mock

from .extract import NO_TEXT_MARKER, TEXT_MARKER
from .schemas import Extraction, LineItem, NumField, StrField

MONTHS = {
    m.lower(): i
    for i, m in enumerate(
        [
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        ],
        1,
    )  # fmt: skip
} | {
    m.lower(): i
    for i, m in enumerate(
        [
            "Ocak",
            "Şubat",
            "Mart",
            "Nisan",
            "Mayıs",
            "Haziran",
            "Temmuz",
            "Ağustos",
            "Eylül",
            "Ekim",
            "Kasım",
            "Aralık",
        ],
        1,
    )  # fmt: skip
}
FOUND = 0.95
_TR_NUM = re.compile(r"(?<![\d.,])\d{1,3}(?:\.\d{3})*,\d{2}(?![\d])")
_EN_NUM = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})*\.\d{2}(?![\d])")
_ITEM = re.compile(
    r"^\d+\s+(?P<desc>.+?)\s+(?P<hs>\d{4}\.\d{2}(?:\.\d{2}){0,2}|\d{6,10})\s+(?P<qty>[\d.,]+)"
    r"\s+(?P<unit>[^\d\s]\S*)(?:\s+(?P<price>[\d.,]+)\s+(?P<total>[\d.,]+))?\s*$",
    re.M,
)


def _s(v: str | None, c: float = FOUND) -> StrField:
    return StrField(value=v, confidence=c if v is not None else 0.0)


def _n(v: float | None, c: float = FOUND) -> NumField:
    return NumField(value=v, confidence=c if v is not None else 0.0)


def _number_style(text: str) -> str:
    return "tr" if len(_TR_NUM.findall(text)) > len(_EN_NUM.findall(text)) else "en"


def _parse_num(raw: str | None, style: str) -> float | None:
    if raw is None:
        return None
    s = re.sub(r"[^\d.,-]", "", raw)
    s = s.replace(".", "").replace(",", ".") if style == "tr" else s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _safe_date(y: int, m: int, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def parse_date(raw: str | None) -> tuple[str | None, float]:
    """(ISO tarih veya None, güven) döndürür. Alışılmadık biçimlerde güven düşer ya da None döner."""
    if not raw:
        return None, 0.0
    s = raw.strip()
    if m := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s):
        return _safe_date(int(m[1]), int(m[2]), int(m[3])), 0.97
    if m := re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", s):
        return _safe_date(int(m[3]), int(m[2]), int(m[1])), 0.94  # gün-ay-yıl sırası varsayılır
    if m := re.fullmatch(r"(\d{1,2})[./](\d{1,2})[./](\d{2})", s):
        return _safe_date(2000 + int(m[3]), int(m[2]), int(m[1])), 0.55  # yüzyıl tahmin edildi
    if m := re.fullmatch(r"(\d{1,2}) ([^\W\d_]+) (\d{4})", s):
        mon = MONTHS.get(m[2].lower())
        return (_safe_date(int(m[3]), mon, int(m[1])), 0.95) if mon else (None, 0.0)
    if m := re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th) ([^\W\d_]+) (\d{4})", s):
        mon = MONTHS.get(m[2].lower())
        return (_safe_date(int(m[3]), mon, int(m[1])), 0.9) if mon else (None, 0.0)
    if m := re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{2})", s):
        mon = next((i for k, i in MONTHS.items() if k.startswith(m[2].lower())), None)
        return (_safe_date(2000 + int(m[3]), mon, int(m[1])), 0.6) if mon else (None, 0.0)
    return None, 0.0  # ör. "March 15, 2026" bu sezgisel yöntem tarafından anlaşılmaz


def _empty() -> Extraction:
    return Extraction(
        document_type=_s(None), document_number=_s(None), issue_date=_s(None),
        seller_name=_s(None), seller_tax_id=_s(None), buyer_name=_s(None),
        buyer_tax_id=_s(None), currency=_s(None), incoterms=_s(None), items=[],
        gross_weight_kg=_n(None), net_weight_kg=_n(None), package_count=_n(None),
        subtotal=_n(None), vat_amount=_n(None), total_amount=_n(None),
        payment_due_date=_s(None), shipping_from=_s(None), shipping_to=_s(None),
    )  # fmt: skip


def mock_extract(system: str, user: str) -> Extraction:
    if NO_TEXT_MARKER in user or TEXT_MARKER not in user:
        return _empty()  # bir tarama: bu sezgisel yöntem görsel okuyamaz
    text = user.split(TEXT_MARKER, 1)[1].strip()
    style = _number_style(text)

    def grab(pattern: str) -> str | None:
        m = re.search(pattern, text, re.M | re.I)
        return m.group(1).strip() if m else None

    def num(pattern: str) -> float | None:
        return _parse_num(grab(pattern), style)

    seller = r"(?:Satıcı|İhracatçı|Seller|Exporter)"
    buyer = r"(?:Alıcı|İthalatçı|Buyer|Importer)"

    if "PROFORMA" in text:
        dtype = "proforma_invoice"
    elif "PACKING LIST" in text or "ÇEKİ LİSTESİ" in text:
        dtype = "packing_list"
    elif "COMMERCIAL INVOICE" in text or "TİCARİ FATURA" in text:
        dtype = "commercial_invoice"
    else:
        dtype = None

    issue, issue_c = parse_date(grab(r"^(?:Tarih|Date|Düzenleme Tarihi|Issue Date)\s*:\s*(.+)$"))
    due, due_c = parse_date(grab(r"^(?:Vade|Due Date|Ödeme Vadesi|Payment Due)\s*:\s*(.+)$"))

    items = []
    for m in _ITEM.finditer(text):
        items.append(
            LineItem(
                description=_s(m["desc"].strip(), 0.93),
                hs_code=_s(m["hs"], 0.93),
                quantity=_n(_parse_num(m["qty"], style), 0.93),
                unit=_s(m["unit"], 0.93),
                unit_price=_n(_parse_num(m["price"], style), 0.93),
                total=_n(_parse_num(m["total"], style), 0.93),
            )
        )

    return Extraction(
        document_type=_s(dtype),
        document_number=_s(
            grab(
                r"^(?:Fatura|Invoice|Belge|Document|Proforma(?: Invoice)?|Packing List|"
                r"Çeki Listesi)\s*No\s*:\s*(\S+)"
            )
        ),
        issue_date=_s(issue, issue_c),
        seller_name=_s(grab(rf"^{seller}\s*:\s*(.+)$")),
        seller_tax_id=_s(grab(rf"^{seller} (?:Vergi No|Tax ID)\s*:\s*(\S+)")),
        buyer_name=_s(grab(rf"^{buyer}\s*:\s*(.+)$")),
        buyer_tax_id=_s(grab(rf"^{buyer} (?:Vergi No|Tax ID)\s*:\s*(\S+)")),
        currency=_s(grab(r"^(?:Para Birimi|Currency)\s*:\s*([A-Z]{3})\b")),
        incoterms=_s(
            grab(
                r"^(?:Teslim Şekli \(Incoterms\)|Incoterms|Delivery Terms \(Incoterms\))"
                r"\s*:\s*(\w+)"
            )
        ),
        items=items,
        gross_weight_kg=_n(num(r"^(?:Brüt Ağırlık|Gross Weight)\s*:\s*([\d.,]+)\s*kg")),
        net_weight_kg=_n(num(r"^(?:Net Ağırlık|Net Weight)\s*:\s*([\d.,]+)\s*kg")),
        package_count=_n(
            num(r"^(?:Koli Sayısı|Toplam Koli|Total Packages|Number of Packages)\s*:\s*([\d.,]+)")
        ),
        subtotal=_n(num(r"^(?:Ara Toplam|Subtotal)\s*:\s*([\d.,]+)")),
        vat_amount=_n(num(r"^(?:KDV|VAT)\b[^:\n]*:\s*([\d.,]+)")),
        total_amount=_n(num(r"^(?:Genel Toplam|Grand Total|Toplam|Total)\s*\([A-Z]{3}\)\s*:\s*([\d.,]+)")),
        payment_due_date=_s(due, due_c),
        shipping_from=_s(grab(r"^(?:Yükleme Limanı|Port of Loading)\s*:\s*(.+)$")),
        shipping_to=_s(grab(r"^(?:Varış Limanı|Port of Discharge)\s*:\s*(.+)$")),
    )


register_mock(Extraction, mock_extract)
