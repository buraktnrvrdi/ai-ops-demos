"""Sentetik ticari evrak üreticisi (fatura, packing list, proforma).

Her şey kurgusaldır: alıcı "Marmara Gıda İthalat A.Ş.", tedarikçiler uydurmadır, vergi numaraları
bilerek 999 ile başlar. Aynı seed her seferinde aynı çıktıyı verir (metin PDF'leri bayt düzeyinde
tekrarlanabilir; 3 taramada tohumsuz görüntü gürültüsü olduğundan her çalıştırmada farklıdır).

    python sample-data/generate.py [--out sample-data] [--seed 42]

``documents/*.pdf`` ve ``ground_truth/*.json`` yazar (ground truth: kusursuz bir çıkarıcının belgede
*basılı* olan değerler için döndüreceği sonuç; bilerek yanlış toplamlar dahil).
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

# --------------------------------------------------------------------------------------------
# Yazı tipleri (Türkçe karakterler gerekir: ğ ş ı İ ç ö ü). Önce macOS, sonra Linux DejaVu denenir.
# --------------------------------------------------------------------------------------------
_FONT_CANDIDATES = {
    "sans": [
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ],
    "serif": [
        ("/System/Library/Fonts/Supplemental/Georgia.ttf", "/System/Library/Fonts/Supplemental/Georgia Bold.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"),
    ],
    "mono": [
        ("/System/Library/Fonts/Supplemental/Courier New.ttf", "/System/Library/Fonts/Supplemental/Courier New Bold.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"),
    ],
}  # fmt: skip


def register_fonts() -> dict[str, tuple[str, str]]:
    """Her aile için bir normal/kalın çift kaydeder; {aile: (normal, kalın)} adlarını döndürür."""
    out = {}
    for family, options in _FONT_CANDIDATES.items():
        for regular, bold in options:
            if Path(regular).exists() and Path(bold).exists():
                pdfmetrics.registerFont(TTFont(f"{family}", regular))
                pdfmetrics.registerFont(TTFont(f"{family}-b", bold))
                out[family] = (family, f"{family}-b")
                break
        else:
            raise RuntimeError(
                f"No Turkish-capable '{family}' font found. Install DejaVu fonts "
                "(e.g. `apt install fonts-dejavu-core`) or extend _FONT_CANDIDATES."
            )
    return out


# --------------------------------------------------------------------------------------------
# Kurgusal varlıklar ve katalog
# --------------------------------------------------------------------------------------------
BUYER = {
    "name": "Marmara Gıda İthalat A.Ş.",
    "tax_id": "9990001001",
    "address": "Ambarlı Lojistik Cd. No:12, Avcılar / İstanbul, Türkiye",
}

SUPPLIERS = [
    {"code": "EZ", "name": "Ege Zeytin Ürünleri San. Ltd. Şti.", "country": "TR", "tax_id": "9990112233",
     "address": "Organize Sanayi Böl. 5. Sk. No:3, Bornova / İzmir", "currency": "TRY", "vat": 10, "port": "İzmir"},
    {"code": "RF", "name": "Rhein Feinkost GmbH", "country": "DE", "tax_id": "DE999000111",
     "address": "Hafenstraße 14, 20457 Hamburg, Germany", "currency": "EUR", "vat": 19, "port": "Hamburg"},
    {"code": "PB", "name": "Pasta Bella S.r.l.", "country": "IT", "tax_id": "IT99900011122",
     "address": "Via del Porto 8, 16126 Genova, Italy", "currency": "EUR", "vat": 22, "port": "Genoa"},
    {"code": "SS", "name": "Shenzhen Sunrise Foods Co., Ltd.", "country": "CN", "tax_id": "91440300999000111X",
     "address": "No. 88 Yantian Road, Shenzhen, China", "currency": "USD", "vat": 0, "port": "Shenzhen"},
    {"code": "PM", "name": "Polska Mleczarnia Sp. z o.o.", "country": "PL", "tax_id": "PL9990001112",
     "address": "ul. Portowa 21, 81-340 Gdynia, Poland", "currency": "EUR", "vat": 23, "port": "Gdynia"},
]  # fmt: skip

DEST_PORTS = ["Mersin", "Ambarlı (İstanbul)", "İzmir Alsancak"]
INCOTERMS = ["FOB", "CIF", "EXW", "CFR", "DAP", "FCA"]

# anahtar, tr, en, gtip, tr_birim, en_birim, birim fiyat (EUR), miktar aralığı
CATALOG = [
    ("oo", "Sızma Zeytinyağı 1 L", "Extra Virgin Olive Oil 1 L", "1509.20", "adet", "pcs", 6.8, (500, 3000)),
    ("pasta", "Spagetti Makarna 500 g", "Spaghetti Pasta 500 g", "1902.19", "adet", "pcs", 0.9, (2000, 12000)),
    ("cheese", "Beyaz Peynir 800 g", "White Cheese 800 g", "0406.90", "adet", "pcs", 5.2, (300, 2000)),
    ("paste", "Domates Salçası 700 g", "Tomato Paste 700 g", "2002.90", "adet", "pcs", 1.4, (1000, 8000)),
    ("sugar", "Toz Şeker 50 kg", "Granulated Sugar 50 kg", "1701.99", "çuval", "bag", 28.0, (100, 600)),
    ("biscuit", "Sade Bisküvi 200 g", "Plain Biscuits 200 g", "1905.31", "koli", "ctn", 11.5, (200, 1500)),
    ("water", "Doğal Kaynak Suyu 0,5 L", "Natural Mineral Water 0.5 L", "2201.10", "koli", "ctn", 2.9, (500, 4000)),
    ("coffee", "Kahve Çekirdeği 1 kg", "Coffee Beans 1 kg", "0901.21", "kg", "kg", 9.5, (400, 3000)),
    ("choc", "Sütlü Çikolata 100 g", "Milk Chocolate 100 g", "1806.90", "adet", "pcs", 0.85, (3000, 20000)),
    ("sun", "Ayçiçek Yağı 5 L", "Sunflower Oil 5 L", "1512.19", "adet", "pcs", 7.9, (400, 2500)),
    ("hazel", "Fındık İçi 25 kg", "Hazelnut Kernels 25 kg", "0802.22.00", "çuval", "bag", 140.0, (20, 160)),
]  # fmt: skip

FX = {"EUR": 1.0, "USD": 1.08, "TRY": 36.0}  # yalnızca örnek amaçlı

MONTHS_EN = ["January", "February", "March", "April", "May", "June", "July", "August",
             "September", "October", "November", "December"]  # fmt: skip
MONTHS_TR = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos",
             "Eylül", "Ekim", "Kasım", "Aralık"]  # fmt: skip

TYPES = ["commercial_invoice", "packing_list", "proforma_invoice", "commercial_invoice",
         "packing_list", "commercial_invoice", "proforma_invoice", "commercial_invoice",
         "packing_list", "proforma_invoice"]  # fmt: skip

# Bilinçli zorluklar (üretilen 30 belgenin indeksleri)
TOTAL_MISMATCH = {5, 17, 26}
MISSING = {3: "incoterms", 12: "seller_tax_id", 15: "payment_due_date"}
SCANNED = {9, 16, 24}
DUPLICATE_OF = {11: 1, 27: 7}  # sonraki belge, öncekinin numarasını ve satıcısını yeniden kullanır
ODD_DATE = {0: "dmy_slash_2y", 4: "d_mon_yy", 10: "ordinal", 21: "us_long"}
STD_DATE_STYLES = ["dmy_dot", "dmy_slash", "iso", "d_month"]


# --------------------------------------------------------------------------------------------
# Belge modeli
# --------------------------------------------------------------------------------------------
@dataclass
class Doc:
    idx: int
    doc_type: str
    lang: str
    template: int
    seller: dict
    number: str
    issue: date
    due: date | None
    currency: str
    incoterms: str | None
    vat_rate: int
    items: list[dict]
    subtotal: float
    vat: float
    total: float
    gross: float
    net: float
    packages: int
    ship_from: str
    ship_to: str
    date_style: str
    seller_tax_id: str | None
    defects: list[str] = field(default_factory=list)
    scanned: bool = False

    @property
    def stem(self) -> str:
        return f"doc_{self.idx + 1:02d}_{self.doc_type}"

    @property
    def is_invoice(self) -> bool:
        return self.doc_type != "packing_list"


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def fmt_date(d: date, style: str, lang: str) -> str:
    months = MONTHS_TR if lang == "tr" else MONTHS_EN
    return {
        "dmy_dot": f"{d.day:02d}.{d.month:02d}.{d.year}",
        "dmy_slash": f"{d.day:02d}/{d.month:02d}/{d.year}",
        "iso": d.isoformat(),
        "d_month": f"{d.day} {months[d.month - 1]} {d.year}",
        "dmy_slash_2y": f"{d.day:02d}/{d.month:02d}/{d.year % 100:02d}",
        "d_mon_yy": f"{d.day:02d}-{MONTHS_EN[d.month - 1][:3]}-{d.year % 100:02d}",
        "ordinal": f"{_ordinal(d.day)} {MONTHS_EN[d.month - 1]} {d.year}",
        "us_long": f"{MONTHS_EN[d.month - 1]} {d.day}, {d.year}",
    }[style]


def fmt_num(x: float, lang: str, decimals: int = 2) -> str:
    s = f"{x:,.{decimals}f}"  # 1,234.56
    return s.replace(",", "X").replace(".", ",").replace("X", ".") if lang == "tr" else s


def build_docs(seed: int = 42, count: int = 30) -> list[Doc]:
    rng = random.Random(seed)
    docs: list[Doc] = []
    for i in range(count):
        src = DUPLICATE_OF.get(i)
        seller = SUPPLIERS[(src if src is not None else i) % len(SUPPLIERS)]
        doc_type = TYPES[(src if src is not None else i) % 10]
        lang = "tr" if seller["country"] == "TR" or i % 7 == 3 else "en"
        currency = seller["currency"]
        issue = date(2026, 1, 5) + timedelta(days=rng.randint(0, 300))
        due = issue + timedelta(days=rng.choice([30, 45, 60])) if doc_type == "commercial_invoice" else None

        items = []
        for _key, tr, en, hs, u_tr, u_en, eur_price, (qlo, qhi) in rng.sample(CATALOG, rng.randint(4, 7)):
            qty = rng.randint(qlo, qhi)
            price = round(eur_price * FX[currency] * rng.uniform(0.92, 1.08), 2)
            items.append(
                {
                    "description": tr if lang == "tr" else en,
                    "hs_code": hs,
                    "quantity": float(qty),
                    "unit": u_tr if lang == "tr" else u_en,
                    "unit_price": price if doc_type != "packing_list" else None,
                    "total": round(qty * price, 2) if doc_type != "packing_list" else None,
                }
            )
        subtotal = round(sum(it["total"] for it in items), 2) if doc_type != "packing_list" else 0.0
        vat = round(subtotal * seller["vat"] / 100, 2)
        total = round(subtotal + vat, 2)
        pkgs = sum(int(it["quantity"]) for it in items) // rng.randint(8, 20) + 1
        net = round(sum(it["quantity"] for it in items) * rng.uniform(0.5, 4.0), 2)
        gross = round(net * rng.uniform(1.04, 1.12), 2)

        prefix = {"commercial_invoice": "INV", "packing_list": "PL", "proforma_invoice": "PF"}[doc_type]
        number = f"{prefix}-{seller['code']}-2026-{rng.randint(100, 899):04d}"
        if src is not None:
            number = docs[src].number  # daha önce kullanılmış numarayla yeniden gönderilen belge

        doc = Doc(
            idx=i, doc_type=doc_type, lang=lang, template=i % 3, seller=seller, number=number,
            issue=issue, due=due, currency=currency, incoterms=rng.choice(INCOTERMS),
            vat_rate=seller["vat"], items=items, subtotal=subtotal, vat=vat, total=total,
            gross=gross, net=net, packages=pkgs, ship_from=seller["port"],
            ship_to=rng.choice(DEST_PORTS), date_style=ODD_DATE.get(i, STD_DATE_STYLES[i % 4]),
            seller_tax_id=seller["tax_id"],
        )  # fmt: skip

        if i in ODD_DATE:
            doc.defects.append("odd_date_format")
        if i in TOTAL_MISMATCH and doc.is_invoice:
            doc.subtotal = round(doc.subtotal + rng.choice([-1, 1]) * rng.uniform(40, 400), 2)
            doc.defects.append("total_mismatch")  # basılı ara toplam artık kalemlerle uyuşmuyor
        if i in MISSING:
            field_name = MISSING[i]
            if field_name == "incoterms":
                doc.incoterms = None
            elif field_name == "seller_tax_id":
                doc.seller_tax_id = None
            else:
                doc.due = None
            doc.defects.append(f"missing_field:{field_name}")
        if i in DUPLICATE_OF:
            doc.defects.append("duplicate_number")
        if i in SCANNED:
            doc.scanned = True
            doc.defects.append("scanned")
        docs.append(doc)
    return docs


# --------------------------------------------------------------------------------------------
# Etiketler (her kavram için iki ifade biçimi; belgeler birbirine benzemesin)
# --------------------------------------------------------------------------------------------
TITLES = {
    ("commercial_invoice", "tr"): "TİCARİ FATURA",
    ("commercial_invoice", "en"): "COMMERCIAL INVOICE",
    ("packing_list", "tr"): "ÇEKİ LİSTESİ",
    ("packing_list", "en"): "PACKING LIST",
    ("proforma_invoice", "tr"): "PROFORMA FATURA",
    ("proforma_invoice", "en"): "PROFORMA INVOICE",
}
NUMBER_LABEL = {
    ("commercial_invoice", "tr"): ("Fatura No", "Belge No"),
    ("commercial_invoice", "en"): ("Invoice No", "Document No"),
    ("packing_list", "tr"): ("Çeki Listesi No", "Belge No"),
    ("packing_list", "en"): ("Packing List No", "Document No"),
    ("proforma_invoice", "tr"): ("Proforma No", "Belge No"),
    ("proforma_invoice", "en"): ("Proforma Invoice No", "Document No"),
}
L = {  # anahtar -> {dil: (biçim A, biçim B)}
    "date": {"tr": ("Tarih", "Düzenleme Tarihi"), "en": ("Date", "Issue Date")},
    "due": {"tr": ("Vade", "Ödeme Vadesi"), "en": ("Due Date", "Payment Due")},
    "incoterms": {"tr": ("Teslim Şekli (Incoterms)", "Incoterms"), "en": ("Incoterms", "Delivery Terms (Incoterms)")},
    "seller": {"tr": ("Satıcı", "İhracatçı"), "en": ("Seller", "Exporter")},
    "buyer": {"tr": ("Alıcı", "İthalatçı"), "en": ("Buyer", "Importer")},
    "seller_tax": {"tr": ("Satıcı Vergi No", "İhracatçı Vergi No"), "en": ("Seller Tax ID", "Exporter Tax ID")},
    "buyer_tax": {"tr": ("Alıcı Vergi No", "İthalatçı Vergi No"), "en": ("Buyer Tax ID", "Importer Tax ID")},
    "currency": {"tr": ("Para Birimi", "Para Birimi"), "en": ("Currency", "Currency")},
    "from": {"tr": ("Yükleme Limanı", "Yükleme Limanı"), "en": ("Port of Loading", "Port of Loading")},
    "to": {"tr": ("Varış Limanı", "Varış Limanı"), "en": ("Port of Discharge", "Port of Discharge")},
    "packages": {"tr": ("Koli Sayısı", "Toplam Koli"), "en": ("Total Packages", "Number of Packages")},
    "gross": {"tr": ("Brüt Ağırlık", "Brüt Ağırlık"), "en": ("Gross Weight", "Gross Weight")},
    "net": {"tr": ("Net Ağırlık", "Net Ağırlık"), "en": ("Net Weight", "Net Weight")},
    "subtotal": {"tr": ("Ara Toplam", "Ara Toplam"), "en": ("Subtotal", "Subtotal")},
    "vat": {"tr": ("KDV", "KDV"), "en": ("VAT", "VAT")},
    "total": {"tr": ("Genel Toplam", "Toplam"), "en": ("Grand Total", "Total")},
}  # fmt: skip
TABLE_HEAD = {
    "tr": ["No", "Açıklama", "GTİP", "Miktar", "Birim", "Birim Fiyat", "Tutar"],
    "en": ["No", "Description", "HS Code", "Qty", "Unit", "Unit Price", "Amount"],
}
FOOTNOTE = {
    "tr": "Bu belge sentetiktir ve yalnızca demo amaçlıdır.",
    "en": "This is a synthetic document for demonstration purposes only.",
}


def label(key: str, doc: Doc) -> str:
    variant = 0 if doc.idx % 2 == 0 else 1
    if key == "number":
        return NUMBER_LABEL[(doc.doc_type, doc.lang)][variant]
    return L[key][doc.lang][variant]


def header_lines(doc: Doc) -> dict[str, list[str]]:
    """Tüm şablonların paylaştığı metin gruplarını ('Etiket: değer' satırları) döndürür."""
    lang = doc.lang
    meta = [
        f"{label('number', doc)}: {doc.number}",
        f"{label('date', doc)}: {fmt_date(doc.issue, doc.date_style, lang)}",
    ]
    if doc.due:
        meta.append(f"{label('due', doc)}: {fmt_date(doc.due, doc.date_style, lang)}")
    if doc.incoterms and doc.is_invoice:
        meta.append(f"{label('incoterms', doc)}: {doc.incoterms}")
    if doc.is_invoice:
        meta.append(f"{label('currency', doc)}: {doc.currency}")
    parties = [f"{label('seller', doc)}: {doc.seller['name']}", doc.seller["address"]]
    if doc.seller_tax_id:
        parties.append(f"{label('seller_tax', doc)}: {doc.seller_tax_id}")
    parties += [f"{label('buyer', doc)}: {BUYER['name']}", BUYER["address"],
                f"{label('buyer_tax', doc)}: {BUYER['tax_id']}"]  # fmt: skip
    ship = [f"{label('from', doc)}: {doc.ship_from}", f"{label('to', doc)}: {doc.ship_to}"]
    return {"meta": meta, "parties": parties, "ship": ship}


def totals_lines(doc: Doc) -> list[str]:
    lang = doc.lang
    lines = [
        f"{label('packages', doc)}: {doc.packages}",
        f"{label('gross', doc)}: {fmt_num(doc.gross, lang)} kg",
        f"{label('net', doc)}: {fmt_num(doc.net, lang)} kg",
    ]
    if doc.doc_type == "proforma_invoice":
        lines = []  # bu demoda proformalarda ağırlık yok
    if doc.is_invoice:
        pct = f"%{doc.vat_rate}" if lang == "tr" else f"{doc.vat_rate}%"
        lines += [
            f"{label('subtotal', doc)}: {fmt_num(doc.subtotal, lang)}",
            f"{label('vat', doc)} ({pct}): {fmt_num(doc.vat, lang)}",
            f"{label('total', doc)} ({doc.currency}): {fmt_num(doc.total, lang)}",
        ]
    return lines


def table_rows(doc: Doc) -> list[list[str]]:
    rows = []
    for n, it in enumerate(doc.items, 1):
        row = [
            str(n),
            it["description"],
            it["hs_code"],
            fmt_num(it["quantity"], doc.lang, 0),
            it["unit"],
        ]
        if doc.is_invoice:
            row += [fmt_num(it["unit_price"], doc.lang), fmt_num(it["total"], doc.lang)]
        rows.append(row)
    return rows


# --------------------------------------------------------------------------------------------
# Çizim (üç farklı tasarım)
# --------------------------------------------------------------------------------------------
def _columns(doc: Doc, x0: float) -> list[tuple[str, float, str]]:
    heads = TABLE_HEAD[doc.lang]
    widths = [24, 200, 64, 52, 42, 66, 70]
    aligns = ["l", "l", "l", "r", "l", "r", "r"]
    if not doc.is_invoice:
        heads, widths, aligns = heads[:5], [28, 280, 80, 70, 60], ["l", "l", "l", "r", "l"]
    cols, x = [], x0
    for h, w, a in zip(heads, widths, aligns, strict=True):
        cols.append((h, x, a))
        x += w
    return cols + [("", x, "l")]  # son eleman sağ kenarı verir


def _draw_table(c, doc, x0, y, fonts, *, head_fill, head_text, grid, size=8.5):
    reg, bold = fonts
    cols = _columns(doc, x0)
    right = cols[-1][1]
    row_h = 17
    if head_fill is not None:
        c.setFillColor(head_fill)
        c.rect(x0 - 4, y - 5, right - x0 + 8, row_h, stroke=0, fill=1)
    c.setFillColor(head_text)
    c.setFont(bold, size)
    for (text, x, a), nxt in zip(cols[:-1], cols[1:], strict=True):
        (c.drawRightString(nxt[1] - 6, y, text) if a == "r" else c.drawString(x, y, text))
    c.setFillColor(colors.black)
    c.setFont(reg, size)
    y -= row_h
    for row in table_rows(doc):
        for (_, x, a), nxt, text in zip(cols[:-1], cols[1:], row, strict=True):
            (c.drawRightString(nxt[1] - 6, y, text) if a == "r" else c.drawString(x, y, text))
        if grid:
            c.setStrokeColor(colors.lightgrey)
            c.line(x0 - 4, y - 5, right + 4, y - 5)
        y -= row_h
    return y


def _draw_lines(c, lines, x, y, font, size, lead=13):
    c.setFont(font, size)
    for ln in lines:
        c.drawString(x, y, ln)
        y -= lead
    return y


def _draw_totals(c, doc, x, y, fonts, size=9.5, align="right"):
    reg, bold = fonts
    for ln in totals_lines(doc):
        is_total = ln.startswith(label("total", doc))
        c.setFont(bold if is_total else reg, size)
        (c.drawRightString(x, y, ln) if align == "right" else c.drawString(x, y, ln))
        y -= 14
    return y


def render_pdf(doc: Doc, path: Path, fonts: dict[str, tuple[str, str]]) -> None:
    c = canvas.Canvas(str(path), pagesize=A4, invariant=1)  # tekrarlanabilir baytlar
    w, h = A4
    title = TITLES[(doc.doc_type, doc.lang)]
    groups = header_lines(doc)
    c.setTitle(f"{title} {doc.number}")

    if doc.template == 0:  # klasik: ortalı başlık, alt alta bloklar, çizgili tablo
        reg, bold = fonts["sans"]
        c.setFont(bold, 18)
        c.drawCentredString(w / 2, h - 60, title)
        c.line(50, h - 70, w - 50, h - 70)
        y = _draw_lines(c, groups["meta"], 50, h - 95, reg, 10)
        y = _draw_lines(c, groups["parties"], 50, y - 12, reg, 10)
        y = _draw_lines(c, groups["ship"], 50, y - 12, reg, 10)
        y = _draw_table(
            c,
            doc,
            50,
            y - 22,
            (reg, bold),
            head_fill=colors.whitesmoke,
            head_text=colors.black,
            grid=True,
        )
        _draw_totals(c, doc, w - 54, y - 16, (reg, bold))
    elif doc.template == 1:  # modern: renkli bant, gölgeli bilgi kutuları, serifli gövde
        reg, bold = fonts["serif"]
        navy = colors.HexColor("#1f3a5f")
        c.setFillColor(navy)
        c.rect(0, h - 90, w, 90, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont(bold, 22)
        c.drawString(50, h - 55, title)
        c.setFont(reg, 9)
        c.drawRightString(w - 50, h - 55, doc.seller["name"])
        c.setFillColor(colors.HexColor("#eef2f7"))
        c.rect(40, h - 215, w - 80, 105, stroke=0, fill=1)
        c.setFillColor(colors.black)
        _draw_lines(c, groups["meta"], 52, h - 126, reg, 10)
        _draw_lines(c, groups["ship"], 330, h - 132, reg, 10)
        yy = h - 235
        yy = _draw_lines(c, groups["parties"], 50, yy, reg, 10)
        yy = _draw_table(
            c,
            doc,
            50,
            yy - 20,
            (reg, bold),
            head_fill=navy,
            head_text=colors.white,
            grid=True,
            size=9,
        )
        _draw_totals(c, doc, w - 54, yy - 16, (reg, bold), size=10)
    else:  # kompakt: sabit genişlikli yazı, iki sütun, az çizgi
        reg, bold = fonts["mono"]
        c.setFont(bold, 14)
        c.drawString(40, h - 50, f"== {title} ==")
        y1 = _draw_lines(c, groups["meta"], 40, h - 75, reg, 9, lead=12)
        y2 = _draw_lines(c, groups["ship"], 330, h - 81, reg, 9, lead=12)
        y = _draw_lines(c, groups["parties"], 40, min(y1, y2) - 14, reg, 9, lead=12)
        y = _draw_table(
            c,
            doc,
            40,
            y - 20,
            (reg, bold),
            head_fill=None,
            head_text=colors.black,
            grid=False,
            size=8,
        )
        c.setDash(2, 2)
        c.line(36, y + 6, w - 36, y + 6)
        c.setDash()
        _draw_totals(c, doc, 40, y - 12, (reg, bold), size=9, align="left")

    c.setFont(fonts["sans"][0], 7)
    c.setFillColor(colors.grey)
    c.drawString(40, 28, FOOTNOTE[doc.lang])
    c.showPage()
    c.save()


def make_scanned(path: Path, seed: int) -> None:
    """PDF'i gürültülü, hafif döndürülmüş bir raster taramayla değiştirir (metin katmanı yok)."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageDraw, ImageFilter

    rng = random.Random(seed)
    page = pdfium.PdfDocument(str(path))[0]
    img = page.render(scale=1.6).to_pil().convert("L")
    img = img.rotate(rng.uniform(-1.6, 1.6), expand=True, fillcolor=255, resample=Image.BICUBIC)
    img = img.filter(ImageFilter.GaussianBlur(0.9))
    noise = Image.effect_noise(img.size, 38)
    img = Image.blend(img, noise, 0.16)
    draw = ImageDraw.Draw(img)
    for _ in range(900):  # toz lekeleri
        x, y = rng.randrange(img.width), rng.randrange(img.height)
        draw.point((x, y), fill=rng.randint(0, 90))
    img.convert("RGB").save(path, "PDF", resolution=110)


# --------------------------------------------------------------------------------------------
# Ground truth + komut satırı
# --------------------------------------------------------------------------------------------
def ground_truth(doc: Doc) -> dict:
    inv = doc.is_invoice
    packing_like = doc.doc_type != "proforma_invoice"
    return {
        "file": f"{doc.stem}.pdf",
        "document_type": doc.doc_type,
        "document_number": doc.number,
        "issue_date": doc.issue.isoformat(),
        "seller_name": doc.seller["name"],
        "seller_tax_id": doc.seller_tax_id,
        "buyer_name": BUYER["name"],
        "buyer_tax_id": BUYER["tax_id"],
        "currency": doc.currency if inv else None,
        "incoterms": doc.incoterms if inv else None,
        "items": doc.items,
        "gross_weight_kg": doc.gross if packing_like else None,
        "net_weight_kg": doc.net if packing_like else None,
        "package_count": float(doc.packages) if packing_like else None,
        "subtotal": doc.subtotal if inv else None,
        "vat_amount": doc.vat if inv else None,
        "total_amount": doc.total if inv else None,
        "payment_due_date": doc.due.isoformat() if doc.due else None,
        "shipping_from": doc.ship_from,
        "shipping_to": doc.ship_to,
        "meta": {
            "lang": doc.lang,
            "template": doc.template,
            "defects": doc.defects,
            # doğrulayıcının yakalaması beklenen kusurlar (tarama kalitesi / tarih biçimi hariç hepsi)
            "expect_review": any(
                d.startswith(("total_mismatch", "missing_field", "duplicate_number")) for d in doc.defects
            ),
        },
    }


def generate(out: Path, seed: int = 42, count: int = 30) -> list[Doc]:
    fonts = register_fonts()
    (out / "documents").mkdir(parents=True, exist_ok=True)
    (out / "ground_truth").mkdir(parents=True, exist_ok=True)
    docs = build_docs(seed, count)
    for doc in docs:
        pdf = out / "documents" / f"{doc.stem}.pdf"
        render_pdf(doc, pdf, fonts)
        if doc.scanned:
            make_scanned(pdf, seed + doc.idx)
        gt = out / "ground_truth" / f"{doc.stem}.json"
        gt.write_text(json.dumps(ground_truth(doc), ensure_ascii=False, indent=2), encoding="utf-8")
    return docs


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path(__file__).parent)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    docs = generate(args.out, args.seed)
    print(f"{len(docs)} belge üretildi: {args.out}/documents")
