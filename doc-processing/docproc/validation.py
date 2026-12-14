"""Bir LLM çıkarımının kural tabanlı doğrulaması.

Başarısız her kural bir :class:`Issue` ekler ve ilgili alanların güvenini sınırlar; böylece
yanlış ama kendinden emin bir model bile inceleme kuyruğuna düşer.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from datetime import date, timedelta

from .doctypes import REGISTRY
from .schemas import SCALAR_FIELDS, Extraction, Issue, NumField, StrField, ValidatedDocument

REVIEW_THRESHOLD = 0.80
PENALTY_CAP = 0.40

# Yaygın ISO 4217 kodları (pratik bir alt küme; standardın tam listesi değil).
ISO_CURRENCIES = {
    "EUR", "USD", "TRY", "GBP", "CNY", "PLN", "CHF", "JPY", "RON", "BGN", "CZK", "HUF",
    "AED", "SAR", "RUB", "INR", "KRW", "CAD", "AUD", "SEK", "NOK", "DKK", "UAH", "EGP",
    "ILS", "MXN", "BRL", "ZAR", "SGD", "HKD", "THB", "VND", "IDR", "MYR", "PKR", "RSD",
}  # fmt: skip
# Demodaki ülkelerde (TR, DE, IT, PL, ...) görülen KDV oranları, yüzde olarak.
PLAUSIBLE_VAT_RATES = (0, 1, 8, 10, 18, 19, 20, 21, 22, 23)
INCOTERMS = {"EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP", "FAS", "FOB", "CFR", "CIF"}
HS_RE = re.compile(r"^\d{4}\.\d{2}(\.\d{2}(\.\d{2})?)?$|^\d{6,10}$")


IsDuplicate = Callable[[str, str], bool]

# Kapalı kümeli / biçimi başka kurallarla denetlenen metin alanları: OCR ve kaynak-metin
# kontrollerinin dışında kalır. Serbest metin alanlarının (ad, adres, açıklama) böyle bir
# güvencesi yoktur; sayısal alanlar ise toplam/KDV kurallarıyla zaten çapraz kontrol edilir.
CLOSED_SET_FIELDS = {"document_type", "currency", "incoterms"}
# PDF'in metin katmanında kelimesi kelimesine bulunması gereken alanlar.
GROUNDED_FIELDS = [
    "document_number", "seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id",
    "shipping_from", "shipping_to",
]  # fmt: skip


def _squash(text: str) -> str:
    """Karşılaştırma için: aksan/İ-noktası ve büyük-küçük harf farkını, tüm boşlukları yok sayar.

    Noktalama bilerek korunur (``Sp.`` ile ``Sp:`` farklı sayılır). PDF satır sonları uzun adları
    bölebildiği için boşluklar tamamen atılır.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\s+", "", stripped.casefold().replace("ı", "i"))  # noktasız ı ayrışmaz


def _number_forms(value: float) -> set[str]:
    """Bir tutarın belgede basılabilecek yaygın yazımları (1,234.50 / 1.234,50 / 1234.50 / tam sayı)."""
    en = f"{value:,.2f}"
    forms = {
        en,
        en.replace(",", "X").replace(".", ",").replace("X", "."),
        f"{value:.2f}",
        f"{value:.2f}".replace(".", ","),
    }
    # Küçük tam sayılar ondalıksız aranmaz: "1" metinde her yerde ("INV-1") eşleşirdi.
    # Ondalıksız basılmış küçük bir tutar bu yüzden incelemeye düşer (güvenli taraf).
    if float(value).is_integer() and value >= 100:
        i = int(value)
        forms |= {str(i), f"{i:,}", f"{i:,}".replace(",", ".")}
    return forms


def _number_in_text(value: float, text: str) -> bool:
    return any(re.search(rf"(?<![\d.,]){re.escape(f)}(?!\d)", text) for f in _number_forms(value))


def _parse_iso(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _close(a: float, b: float, abs_: float = 0.05) -> bool:
    """Para karşılaştırması: yalnızca mutlak tolerans (göreli tolerans büyük toplam hatalarını gizler)."""
    return abs(a - b) <= abs_ + 1e-9


def validate(
    extraction: Extraction,
    *,
    is_duplicate: IsDuplicate | None = None,
    today: date | None = None,
    threshold: float = REVIEW_THRESHOLD,
    source: str = "text",
    source_text: str | None = None,
    hidden_chars: int = 0,
    injection_hits: int = 0,
    extra_issues: list[Issue] | None = None,
    required: list[str] | None = None,
    line_vat_rates: list[float | None] | None = None,
) -> ValidatedDocument:
    """``required`` belge türünün zorunlu alanlarının yerine geçer (ör. e-Fatura'da teslim şekli yalnızca
    ihracatta aranır). ``line_vat_rates`` verilirse (e-Fatura) KDV, ortalama orana göre değil her kalemin
    kendi oranıyla hesaplanıp karşılaştırılır (%20 ve %10 kalemli fatura "olağandışı" sayılmasın)."""
    ex = extraction.model_copy(deep=True)
    today = today or date.today()
    issues: list[Issue] = []

    def issue(code: str, fields: list[str], message: str) -> None:
        for f in fields:
            issues.append(Issue(code=code, field=f, message=message))

    doc_type = ex.document_type.value
    type_def = REGISTRY.get(doc_type)
    is_invoice = bool(type_def and type_def.totals_check)  # kalem, ara toplam ve KDV kontrolleri

    # -- belge türü --------------------------------------------------------------------
    if type_def is None:
        issue("invalid_document_type", ["document_type"], "Belge türü tanınmadı.")

    # -- zorunlu alanlar ------------------------------------------------------------------
    required_fields = required if required is not None else REGISTRY.required(doc_type)
    for name in required_fields:
        if getattr(ex, name).value is None:
            issue("missing_field", [name], f"Zorunlu alan bulunamadı: {name}.")
    if not ex.items:
        issue("missing_items", ["items"], "Kalem tablosu bulunamadı.")

    # -- tarihler ----------------------------------------------------------------------------
    issued = _parse_iso(ex.issue_date.value)
    if ex.issue_date.value and issued is None:
        issue("invalid_date", ["issue_date"], "Belge tarihi geçerli bir tarih değil.")
    elif issued and issued > today + timedelta(days=30):
        issue("future_date", ["issue_date"], "Belge tarihi gelecekte görünüyor.")
    due = _parse_iso(ex.payment_due_date.value)
    if ex.payment_due_date.value and due is None:
        issue("invalid_date", ["payment_due_date"], "Ödeme vadesi geçerli bir tarih değil.")
    elif due and issued and due < issued:
        issue("due_before_issue", ["payment_due_date"], "Vade tarihi belge tarihinden önce.")

    # -- para birimi / incoterms -------------------------------------------------------------
    cur = ex.currency.value
    if cur and cur.upper() not in ISO_CURRENCIES:
        issue("invalid_currency", ["currency"], f"Para birimi ISO koduna uymuyor: {cur}.")
    inc = ex.incoterms.value
    if inc and inc.upper() not in INCOTERMS:
        issue("invalid_incoterms", ["incoterms"], f"Bilinmeyen Incoterms: {inc}.")

    # -- mükerrer -----------------------------------------------------------------------
    num, seller = ex.document_number.value, ex.seller_name.value
    if num and seller and is_duplicate and is_duplicate(num, seller):
        issue(
            "duplicate_document",
            ["document_number"],
            "Bu belge numarası bu satıcı için daha önce işlendi (mükerrer).",
        )

    # -- kalemler -----------------------------------------------------------------------
    for i, it in enumerate(ex.items):
        hs = it.hs_code.value
        if hs and not HS_RE.match(hs.strip()):
            issue("invalid_hs_code", [f"items[{i}].hs_code"], f"HS kodu biçimi geçersiz: {hs}.")
        q = it.quantity.value
        if q is not None and q <= 0:
            issue("invalid_quantity", [f"items[{i}].quantity"], "Miktar sıfır veya negatif.")
        if is_invoice:
            p, t = it.unit_price.value, it.total.value
            if None not in (q, p, t) and not _close(q * p, t, abs_=0.02):
                issue(
                    "line_total_mismatch",
                    [f"items[{i}].quantity", f"items[{i}].unit_price", f"items[{i}].total"],
                    f"Kalem {i + 1}: miktar × birim fiyat toplamla uyuşmuyor.",
                )

    # -- toplamlar (faturalar) ----------------------------------------------------------------
    if is_invoice:
        sub, vat, tot = ex.subtotal.value, ex.vat_amount.value, ex.total_amount.value
        item_totals = [it.total.value for it in ex.items]
        if sub is not None and item_totals and None not in item_totals:
            if not _close(sum(item_totals), sub, abs_=0.01 * len(item_totals) + 0.04):
                issue(
                    "subtotal_mismatch",
                    ["subtotal"] + [f"items[{i}].total" for i in range(len(ex.items))],
                    f"Kalem toplamı ({sum(item_totals):.2f}) ara toplamla ({sub:.2f}) uyuşmuyor.",
                )
        if sub is not None and tot is not None:
            expected = sub + (vat or 0.0)
            if not _close(expected, tot):
                issue(
                    "grand_total_mismatch",
                    ["subtotal", "vat_amount", "total_amount"],
                    f"Ara toplam + KDV ({expected:.2f}) genel toplamla ({tot:.2f}) uyuşmuyor.",
                )
        line_totals = [it.total.value for it in ex.items]
        if (
            line_vat_rates
            and vat is not None
            and len(line_vat_rates) == len(line_totals)
            and all(r is not None for r in line_vat_rates)
            and all(t is not None for t in line_totals)
        ):
            expected_vat = sum(t * r / 100 for t, r in zip(line_totals, line_vat_rates, strict=True))
            if not _close(expected_vat, vat, abs_=0.02 * len(line_totals) + 0.05):
                issue(
                    "vat_mismatch",
                    ["vat_amount"],
                    f"Kalemlerin KDV toplamı ({expected_vat:.2f}) faturadaki KDV ile ({vat:.2f}) uyuşmuyor.",
                )
        elif sub and vat is not None:
            rate = vat / sub * 100
            if not any(abs(rate - r) <= 0.6 for r in PLAUSIBLE_VAT_RATES):
                issue("implausible_vat", ["vat_amount"], f"KDV oranı olağandışı (%{rate:.1f}).")

    # -- ağırlık / koli ---------------------------------------------------------------
    g, n = ex.gross_weight_kg.value, ex.net_weight_kg.value
    if g is not None and n is not None and n > g + 1e-6:
        issue(
            "net_exceeds_gross",
            ["gross_weight_kg", "net_weight_kg"],
            "Net ağırlık brüt ağırlıktan büyük olamaz.",
        )
    pk = ex.package_count.value
    if pk is not None and (pk <= 0 or abs(pk - round(pk)) > 1e-9):
        issue("invalid_package_count", ["package_count"], "Koli sayısı pozitif tam sayı olmalı.")

    # -- prompt injection belirtileri: gizli metin ve modele hitap eden talimatlar --------------------
    if hidden_chars:
        issue(
            "hidden_text",
            ["document_number"],
            f"Metin katmanında sayfada görünmeyen {hidden_chars} karakter var (beyaz, çok küçük veya sayfa "
            "dışı yazı). Model bu metni görmedi; belgeyi gözle ve dosya olarak kontrol edin.",
        )
    if injection_hits:
        issue(
            "possible_injection",
            ["document_number"],
            f"Belgede yapay zekâya hitap eden {injection_hits} talimat benzeri ifade bulundu ve çıkarıldı. "
            "Çıkarılan değerleri belgeyle karşılaştırın.",
        )

    # -- kaynak güvencesi -------------------------------------------------------------------
    # Metin katmanlı PDF: çıkarılan değer belgenin metninde gerçekten geçmeli. Taranmış PDF'te
    # karşılaştıracak metin yoktur; modelin görüntüden okuduğu serbest metin doğrulanamaz.
    if source == "vision":
        for name in SCALAR_FIELDS:
            f = getattr(ex, name)
            if isinstance(f, StrField) and f.value is not None and name not in CLOSED_SET_FIELDS:
                issue(
                    "ocr_unverified",
                    [name],
                    "Taranmış belge: değer görüntüden okundu, OCR hatası olabilir; gözle doğrulayın.",
                )
        for i, it in enumerate(ex.items):
            for sub in ("description", "hs_code", "unit"):
                if getattr(it, sub).value is not None:
                    issue(
                        "ocr_unverified",
                        [f"items[{i}].{sub}"],
                        "Taranmış belge: değer görüntüden okundu, OCR hatası olabilir; gözle doğrulayın.",
                    )
    elif source_text:
        haystack = _squash(source_text)
        checks = [(n, getattr(ex, n).value) for n in GROUNDED_FIELDS]
        checks += [(f"items[{i}].description", it.description.value) for i, it in enumerate(ex.items)]
        # Tutarlar: model bir talimata uyup değiştirdiyse (ör. toplam 1,00) belgenin metninde bulunmaz.
        money = [(n, getattr(ex, n).value) for n in ("subtotal", "vat_amount", "total_amount")]
        money += [(f"items[{i}].total", it.total.value) for i, it in enumerate(ex.items)]
        for field, value in money:
            if value is not None and not _number_in_text(value, source_text):
                issue(
                    "not_in_source",
                    [field],
                    "Tutar belgenin metninde bulunamadı; model değeri değiştirmiş olabilir.",
                )
        for field, value in checks:
            if value and _squash(value) not in haystack:
                issue(
                    "not_in_source",
                    [field],
                    "Değer belgenin metninde bulunamadı; model değeri değiştirmiş olabilir.",
                )

    issues.extend(extra_issues or [])  # ör. kayıtlı firma/vergi no kontrolleri (companies.py)

    # -- cezaları uygula, inceleme listesini çıkar ---------------------------------------------
    for iss in issues:
        _cap_confidence(ex, iss.field)

    review: list[str] = []
    for name in Extraction.model_fields:
        if name == "items":
            continue
        f: StrField | NumField = getattr(ex, name)
        if f.value is not None and f.confidence < threshold:
            review.append(name)
    for i, it in enumerate(ex.items):
        for sub_name in type(it).model_fields:
            f = getattr(it, sub_name)
            if f.value is not None and f.confidence < threshold:
                review.append(f"items[{i}].{sub_name}")
    for iss in issues:
        if iss.field not in review:
            review.append(iss.field)

    return ValidatedDocument(
        extraction=ex,
        issues=issues,
        review_fields=review,
        overall_confidence=_overall(ex, required_fields),
        needs_review=bool(review or issues),
    )


_ITEM_RE = re.compile(r"^items\[(\d+)\]\.(\w+)$")


def _cap_confidence(ex: Extraction, field: str) -> None:
    m = _ITEM_RE.match(field)
    if m:
        idx, sub = int(m.group(1)), m.group(2)
        if idx < len(ex.items):
            f = getattr(ex.items[idx], sub)
            f.confidence = min(f.confidence, PENALTY_CAP)
    elif field in Extraction.model_fields and field != "items":
        f = getattr(ex, field)
        f.confidence = min(f.confidence, PENALTY_CAP)


def _overall(ex: Extraction, required: list[str]) -> float:
    scores: list[float] = []
    for name in Extraction.model_fields:
        if name == "items":
            continue
        f = getattr(ex, name)
        if f.value is not None:
            scores.append(f.confidence)
        elif name in required:
            scores.append(0.0)
    for it in ex.items:
        for sub_name in type(it).model_fields:
            f = getattr(it, sub_name)
            if f.value is not None:
                scores.append(f.confidence)
    return round(sum(scores) / len(scores), 4) if scores else 0.0
