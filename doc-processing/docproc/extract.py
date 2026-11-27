"""Text/vision extraction: PDF -> LLM -> :class:`Extraction`."""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import pdfplumber

from shared.llm import LLMClient, get_llm

from .schemas import Extraction

MIN_TEXT_CHARS = 40  # below this the PDF is treated as a scan (no usable text layer)
TEXT_MARKER = "=== DOCUMENT TEXT ==="
NO_TEXT_MARKER = "=== NO TEXT LAYER: SEE ATTACHED PAGE IMAGES ==="
MAX_VISION_PAGES = 3

SYSTEM_PROMPT = """You extract structured data from international trade documents \
(commercial invoice, packing list, proforma invoice) written in Turkish or English.

Rules:
- Return every field. If a value is not present in the document, set value to null. Never guess.
- confidence is your honest probability (0-1) that the value is exactly right. Use low values \
for blurry, ambiguous or inferred values; use 0 when the value is null.
- Dates: ISO 8601 (YYYY-MM-DD). If the year has two digits or the day/month order is \
ambiguous, still convert but lower the confidence.
- Numbers: plain decimals with a dot (no thousands separators, no currency symbols). \
Turkish documents write 1.234,56 meaning 1234.56.
- currency: ISO 4217 code. incoterms: the 3-letter Incoterms 2020 code.
- document_type is one of: commercial_invoice, packing_list, proforma_invoice.
- Copy printed values as they are, even if they look inconsistent (wrong totals, odd VAT). \
Validation happens later; do not correct or recompute anything.
- items: one entry per table line, in order."""


@dataclass
class ExtractionResult:
    extraction: Extraction
    source: str  # "text" | "vision"
    provider: str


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
        return ExtractionResult(result, "text", llm.name)
    images = render_pages(path)
    result = llm.complete(
        system=SYSTEM_PROMPT,
        user=NO_TEXT_MARKER,
        schema=Extraction,
        images=images,
    )
    return ExtractionResult(result, "vision", llm.name)
