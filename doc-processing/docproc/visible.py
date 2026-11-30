"""PDF'in **görünen** metni: modele yalnızca insanın sayfada gördüğü içerik verilir.

PDF'in metin katmanı, sayfada görünenden farklı olabilir: beyaz renkli yazı, 1 punto yazı veya sayfanın
dışına çizilmiş yazı gözle görünmez ama ``extract_text`` tarafından okunur. İnceleyen kişi sayfayı görür,
model ise metin katmanını okur; bu fark bir prompt injection kanalıdır (sahte numara, satıcı, talimat).

Bir karakter şu durumlarda **gizli** sayılır:
- boyutu ``MIN_VISIBLE_SIZE`` puntodan küçük,
- sayfanın dışında kalıyor,
- rengi beyaz ve arkasında koyu/renkli bir dolgu (şerit, kutu) yok (renkli bantta beyaz başlık meşrudur).

Gizli metin modele verilmez; bulunması belgeyi insan incelemesine düşürür (``hidden_text``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pdfplumber

MIN_VISIBLE_SIZE = 3.0  # punto; bunun altı gözle okunamaz
_EDGE = 1.0  # sayfa kenarı toleransı


@dataclass
class VisibleText:
    text: str
    hidden_chars: int  # gizli sayılan (boşluk dışı) karakter sayısı
    hidden_text: str  # gizli metnin kendisi (yalnızca raporlama/test için; modele verilmez)


def _is_white(color) -> bool:
    if color is None:
        return False
    if isinstance(color, int | float):
        return color >= 0.98
    vals = tuple(color)
    if len(vals) == 1:
        return vals[0] >= 0.98  # gri tonu
    if len(vals) == 3:
        return all(v >= 0.98 for v in vals)  # RGB
    if len(vals) == 4:
        return all(v <= 0.02 for v in vals)  # CMYK beyaz = mürekkep yok
    return False


def _has_dark_background(char: dict, rects: list[dict]) -> bool:
    cx, cy = (char["x0"] + char["x1"]) / 2, (char["top"] + char["bottom"]) / 2
    for r in rects:
        if r.get("fill") and not _is_white(r.get("non_stroking_color")):
            if r["x0"] <= cx <= r["x1"] and r["top"] <= cy <= r["bottom"]:
                return True
    return False


def _hidden(char: dict, page_w: float, page_h: float, rects: list[dict]) -> bool:
    if char.get("size", 10) < MIN_VISIBLE_SIZE:
        return True
    if (
        char["x1"] < -_EDGE
        or char["x0"] > page_w + _EDGE
        or char["bottom"] < -_EDGE
        or char["top"] > page_h + _EDGE
    ):
        return True
    if _is_white(char.get("non_stroking_color")) and not _has_dark_background(char, rects):
        return True
    return False


def extract_visible(path: Path) -> VisibleText:
    pages: list[str] = []
    hidden_parts: list[str] = []
    hidden_chars = 0
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            rects = page.rects
            is_hidden = lambda ch, p=page, r=rects: _hidden(ch, float(p.width), float(p.height), r)  # noqa: E731
            hidden = [c for c in page.chars if is_hidden(c)]
            hidden_chars += sum(1 for c in hidden if c["text"].strip())
            if hidden:
                hidden_parts.append("".join(c["text"] for c in hidden))
            visible_page = page.filter(
                lambda obj, h=is_hidden: obj.get("object_type") != "char" or not h(obj)
            )
            pages.append(visible_page.extract_text() or "")
    return VisibleText("\n".join(pages).strip(), hidden_chars, "\n".join(hidden_parts).strip())
