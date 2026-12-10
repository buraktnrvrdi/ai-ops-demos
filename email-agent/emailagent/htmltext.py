"""HTML e-postanın **görünen** metni: modele insanın mail istemcisinde gördüğü içerik verilir.

Bir e-postanın düz metin (text/plain) ve HTML (text/html) kısımları farklı olabilir. İnsan genellikle HTML'i
okur, model ise düz metin kısmını. Saldırgan düz metne (veya HTML'de gizlenmiş bir öğeye) yalnızca modelin
göreceği talimat koyabilir. Bu modül HTML'den görünen metni çıkarır:

- ``display:none``, ``visibility:hidden``, ``opacity:0``, çok küçük yazı (3 pt/px altı), sayfa dışına itilmiş
  (``text-indent``/``left`` büyük negatif) ve ``hidden`` öznitelikli öğeler gizli sayılır,
- renkli arka plan olmayan yerde beyaz renkli yazı gizli sayılır (koyu zeminli bir üst öğe varsa görünür),
- ``<script>``, ``<style>``, ``<head>`` ve yorumlar atılır.

``plain_only_words`` düz metinde olup HTML'de görünmeyen kelimeleri sayar (uyumsuzluk göstergesi).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser

_VOID = {"br", "img", "hr", "meta", "link", "input", "area", "base", "col", "embed", "source", "track", "wbr"}
_SKIP = {"script", "style", "head", "title", "noscript"}
_BLOCK = {
    "p",
    "div",
    "br",
    "li",
    "tr",
    "table",
    "ul",
    "ol",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "blockquote",
    "section",
}
_RGB255 = r"\(\s*255\s*,\s*255\s*,\s*255\s*(?:,\s*1(?:\.0)?\s*)?\)"
_WHITE = rf"(?:#fff(?:fff)?|white|rgba?{_RGB255})"


@dataclass
class Visible:
    text: str
    hidden_chars: (
        int  # gizli öğelerde bulunan harf/rakam sayısı (sıfır genişlikli dolgu karakterleri sayılmaz)
    )
    hidden_text: str = ""  # gizli öğelerin metni (yalnızca inceleme için; modele verilmez)


def _style_flags(style: str) -> tuple[bool, bool, bool]:
    """(gizli, beyaz_yazı, koyu_arka_plan) — tek bir öğenin stil özniteliğinden."""
    st = style.lower().replace(" ", "")
    hidden = bool(
        re.search(
            r"display:none|visibility:hidden|opacity:0(?:\.0+)?(?![\d.])|left:-\d{3,}|text-indent:-\d{3,}", st
        )
    )
    m = re.search(r"font-size:([\d.]+)(px|pt)?", st)
    if m and float(m.group(1)) < 3 and (m.group(2) in ("px", "pt") or m.group(1) == "0"):
        hidden = True
    white = bool(re.search(rf"(?<![-\w])color:{_WHITE}", st))
    bg = re.search(r"background(?:-color)?:([^;]+)", st)
    dark_bg = bool(bg and not re.fullmatch(rf"{_WHITE}|transparent|none|inherit", bg.group(1)))
    return hidden, white, dark_bg


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_chars = 0
        self.hidden_parts: list[str] = []
        self._stack: list[tuple[str, bool, bool, bool]] = []  # (etiket, gizli, beyaz, koyu_zemin)

    def _state(self) -> tuple[bool, bool, bool]:
        hidden = any(h for _, h, _, _ in self._stack)
        skip = any(t in _SKIP for t, _, _, _ in self._stack)
        dark = any(d for _, _, _, d in self._stack)
        white = bool(self._stack) and self._stack[-1][2] or any(w for _, _, w, _ in self._stack)
        return hidden or skip or (white and not dark), skip, dark

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        hidden, white, dark = _style_flags(a.get("style") or "")
        hidden = hidden or "hidden" in a
        if (a.get("bgcolor") or "").lower().strip() not in ("", "#fff", "#ffffff", "white"):
            dark = True
        if tag in _BLOCK:
            self.parts.append("\n")
        if tag not in _VOID:
            self._stack.append((tag, hidden, white, dark))

    def handle_startendtag(self, tag, attrs):
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        for i in range(len(self._stack) - 1, -1, -1):
            if self._stack[i][0] == tag:
                del self._stack[i:]
                break
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        hide, skip, _ = self._state()
        if skip:
            return
        if hide:
            self.hidden_chars += sum(1 for c in data if c.isalnum())
            if any(c.isalnum() for c in data) and sum(map(len, self.hidden_parts)) < 5000:
                self.hidden_parts.append(data)
        else:
            self.parts.append(data)


def html_to_visible_text(html: str) -> Visible:
    parser = _Parser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001 - bozuk HTML analizi düşürmemeli
        return Visible("", 0)
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts))
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip()
    return Visible(text, parser.hidden_chars, " ".join(parser.hidden_parts))


def _words(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[^\W_]{2,}", folded)


_URL = re.compile(r"(?:https?://|www\.)\S{0,500}", re.IGNORECASE)


def plain_only_words(plain: str, visible: str) -> tuple[int, float]:
    """(düz metinde olup HTML'de görünmeyen kelime sayısı, düz metindeki kelimelere oranı).

    Düz metin sürümünde bağlantılar adres olarak yazılır ("Öde: https://..."), HTML'de ise düğme/bağlantı
    metni görünür; adresin kelimeleri bu yüzden "gizli metin" sayılmaz. (Modele zaten HTML'in görünen metni
    verilir, düz metindeki adresler ona ulaşmaz.)"""
    plain = _URL.sub(" ", plain)
    pw, vw = _words(plain), set(_words(visible))
    if not pw:
        return 0, 0.0
    only = [w for w in pw if w not in vw]
    return len(only), len(only) / len(pw)
