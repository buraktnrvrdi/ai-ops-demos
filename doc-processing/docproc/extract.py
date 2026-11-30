"""Metin/görüntü çıkarımı: PDF -> LLM -> :class:`Extraction`."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pdfplumber

from shared.llm import LLMClient, get_llm

from .schemas import Extraction

MIN_TEXT_CHARS = 40  # bunun altında PDF bir tarama sayılır (kullanılabilir metin katmanı yok)
TEXT_MARKER = "=== BELGE METNİ ==="
NO_TEXT_MARKER = "=== METİN KATMANI YOK: EKTEKİ SAYFA GÖRÜNTÜLERİNE BAKIN ==="
MAX_VISION_PAGES = 3

SYSTEM_PROMPT = """Türkçe veya İngilizce yazılmış uluslararası ticaret belgelerinden \
(ticari fatura, packing list, proforma fatura) yapılandırılmış veri çıkarırsın.

Kurallar:
- Her alanı döndür. Değer belgede yoksa value alanını null yap. Asla tahmin etme.
- confidence, değerin tam olarak doğru olduğuna dair dürüst olasılığındır (0-1). Bulanık, belirsiz \
veya çıkarım yoluyla bulunan değerlerde düşük, value null ise 0 ver.
- Tarihler: ISO 8601 (YYYY-AA-GG). Yıl iki haneliyse veya gün/ay sırası belirsizse yine çevir \
ama güveni düşür.
- Sayılar: ondalık ayracı nokta olan düz sayı (binlik ayracı ve para simgesi yok). \
Türkçe belgelerde 1.234,56 değeri 1234.56 demektir.
- currency: ISO 4217 kodu. incoterms: 3 harfli Incoterms 2020 kodu.
- document_type şunlardan biri: commercial_invoice, packing_list, proforma_invoice.
- Basılı değerleri tutarsız görünseler bile (yanlış toplam, olağandışı KDV) olduğu gibi kopyala. \
Doğrulama sonra yapılır; hiçbir şeyi düzeltme veya yeniden hesaplama.
- Metin alanlarını (firma adı, adres, kalem açıklaması) belgede basıldığı gibi, harfi harfine kopyala; \
  ambalaj/gramaj bilgisini (ör. "1 kg", "5 L") ürün adından ayırma, noktalama ve aksanları koru.
- items: tablodaki her satır için bir kayıt, sırasıyla."""


@dataclass
class ExtractionResult:
    extraction: Extraction
    source: str  # "text" | "vision"
    provider: str
    text: str = ""  # PDF'in metin katmanı (taranmış belgede boş); kaynak doğrulaması için


def extract_text(path: Path) -> str:
    with pdfplumber.open(path) as pdf:
        pages = [(page.extract_text() or "") for page in pdf.pages]
    return "\n".join(pages).strip()


def render_pages(path: Path, scale: float = 1.6, max_pages: int = MAX_VISION_PAGES) -> list[bytes]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(path))
    images = []
    for i in range(min(len(pdf), max_pages)):
        buf = io.BytesIO()
        pdf[i].render(scale=scale).to_pil().save(buf, format="PNG")
        images.append(buf.getvalue())
    return images


def extract_document(path: Path, llm: LLMClient | None = None) -> ExtractionResult:
    llm = llm or get_llm()
    path = Path(path)
    text = extract_text(path)
    if len(text) >= MIN_TEXT_CHARS:
        result = llm.complete(
            system=SYSTEM_PROMPT,
            user=f"{TEXT_MARKER}\n{text}",
            schema=Extraction,
        )
        return ExtractionResult(result, "text", llm.name, text)
    images = render_pages(path)
    result = llm.complete(
        system=SYSTEM_PROMPT,
        user=NO_TEXT_MARKER,
        schema=Extraction,
        images=images,
    )
    return ExtractionResult(result, "vision", llm.name)
