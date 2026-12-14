"""Ürün adı karşılaştırması: faturadaki kalem ile önceki fatura / sipariş satırı aynı ürün mü?

"Natürel Sızma Zeytinyağı 5 lt" ile "NATUREL SIZMA ZEYTINYAGI 5LT" aynı üründür: aksan, büyük/küçük harf,
noktalama ve boşluklar atılarak karşılaştırılır; çok benzer adlar (yazım farkı) da eşleşir.
"""

from __future__ import annotations

from difflib import SequenceMatcher

from .companies import normalize

SIMILAR_MIN = 0.88


def key(description: str | None) -> str:
    return normalize(description).replace(" ", "")


def similarity(a: str | None, b: str | None) -> float:
    ka, kb = key(a), key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    return SequenceMatcher(None, ka, kb).ratio()


def same(a: str | None, b: str | None) -> bool:
    return similarity(a, b) >= SIMILAR_MIN


def units_compatible(a: str | None, b: str | None) -> bool:
    """Birimlerden biri boşsa ya da aynıysa karşılaştırılabilir (kg ile adet karşılaştırılmaz)."""
    return not a or not b or key(a) == key(b)


def money(value: float, currency: str | None = None) -> str:
    """Türkçe tutar: 1.234,50 TRY."""
    text = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{text} {currency}" if currency else text


def pct(value: float) -> str:
    sign = "+" if value > 0 else ""
    return f"{sign}%{value:.1f}".replace(".", ",")
