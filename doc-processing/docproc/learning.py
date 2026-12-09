# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""İnsan düzeltmelerinden öğrenme: aynı satıcıda aynı hata tekrar edince düzeltme kendiliğinden uygulanır.

İki tür kural vardır:

* **value** — "bu satıcının belgesinde ``currency`` alanı ``TL`` okunduysa ``TRY`` yap". Yalnızca belgeden
  belgeye tekrar eden alanlar öğrenilir (firma adları, vergi no, para birimi, Incoterms, limanlar, kalem
  birimi ve GTİP). Belge no, tutar ve miktar gibi her belgede değişen değerler öğrenilmez.
* **swap_dm** — "bu satıcının tarihlerinde gün ile ay yer değiştiriyor" (05/11 → 11 Mayıs değil 5 Kasım).
  Yalnızca gün 12'den küçük ya da eşitken (iki türlü okunabilen tarihlerde) uygulanır.

Bir kural, insan aynı düzeltmeyi ``LEARN_MIN_COUNT`` kez (varsayılan 2) yaptıktan sonra uygulanır.
Uygulanan her düzeltme denetim kaydına ``learned_correction`` olarak yazılır ve güveni 0.85'tir; belge
diğer kurallara (toplamlar, kaynak metin) yine tabidir. İnsan, öğrenilen bir düzeltmeyi geri alırsa
kural kendiliğinden kapanır.
"""

from __future__ import annotations

import re
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from .companies import core_key
from .db import LearnedRule
from .edits import format_value
from .schemas import Extraction

LEARNABLE_FIELDS = {
    "document_type", "seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id", "currency",
    "incoterms", "shipping_from", "shipping_to",
}  # fmt: skip
LEARNABLE_ITEM_FIELDS = {"unit", "hs_code"}
DATE_FIELDS = {"issue_date", "payment_due_date"}
LEARNED_CONFIDENCE = 0.85
_ITEM = re.compile(r"^items\[\d+\]\.(\w+)$")


def learn_key(ex: Extraction) -> str | None:
    """Kuralların bağlandığı satıcı anahtarı: modelin okuduğu satıcı adının çekirdeği."""
    key = core_key(ex.seller_name.value)
    if key:
        return f"ad:{key}"[:200]
    tax = re.sub(r"\W", "", ex.seller_tax_id.value or "")
    return f"vkn:{tax}"[:200] if tax else None


def rule_field(field: str) -> str | None:
    """Düzeltilen alan adı -> kural alanı (``items[3].unit`` -> ``items.unit``); öğrenilmiyorsa None."""
    m = _ITEM.match(field)
    if m:
        return f"items.{m.group(1)}" if m.group(1) in LEARNABLE_ITEM_FIELDS else None
    if field in LEARNABLE_FIELDS or field in DATE_FIELDS:
        return field
    return None


def _swapped(value: str | None) -> date | None:
    try:
        d = date.fromisoformat(value or "")
    except ValueError:
        return None
    if d.day > 12 or d.day == d.month:
        return None
    try:
        return date(d.year, d.day, d.month)
    except ValueError:
        return None


def record(
    session: Session, key: str | None, field: str, old: str | None, new: str | None
) -> LearnedRule | None:
    """İnsanın yaptığı bir alan düzeltmesini kural olarak kaydeder (veya sayacını artırır)."""
    rf = rule_field(field)
    old, new = (old or "").strip(), (new or "").strip()
    if not key or not rf or not old or not new or old == new:
        return None
    rules = session.scalars(select(LearnedRule).where(LearnedRule.key == key, LearnedRule.field == rf))
    rules = list(rules)
    if rf in DATE_FIELDS:
        sw = _swapped(old)
        if sw is None or sw.isoformat() != new:
            return None
        rule = next((r for r in rules if r.kind == "swap_dm"), None)
        if rule is None:
            rule = LearnedRule(key=key, field=rf, kind="swap_dm", wrong="GG/AA", right="AA/GG", seen=0)
            session.add(rule)
        rule.seen += 1
        rule.active = True
        return rule
    # İnsan, öğrenilmiş bir düzeltmeyi geri aldıysa (right -> wrong) kural kapanır.
    for r in rules:
        if r.kind == "value" and r.active and r.right == old and r.wrong == new:
            r.active = False
            return r
    rule = next((r for r in rules if r.kind == "value" and r.wrong == old), None)
    if rule is None:
        rule = LearnedRule(key=key, field=rf, kind="value", wrong=old[:500], right=new[:500], seen=0)
        session.add(rule)
    elif rule.right != new:  # insan fikrini değiştirdi: yeni düzeltme sayılmaya baştan başlar
        rule.right, rule.seen = new[:500], 0
    rule.seen += 1
    rule.active = True
    return rule


def apply(session: Session, key: str | None, ex: Extraction, min_count: int) -> list[tuple[str, str, str]]:
    """Eşiği geçmiş kuralları çıkarıma uygular; (alan, eski, yeni) listesi döndürür."""
    if not key:
        return []
    rules = session.scalars(
        select(LearnedRule).where(
            LearnedRule.key == key, LearnedRule.active.is_(True), LearnedRule.seen >= min_count
        )
    )
    changed: list[tuple[str, str, str]] = []
    for rule in rules:
        hits = 0
        if rule.kind == "swap_dm" and rule.field in DATE_FIELDS:
            f = getattr(ex, rule.field)
            sw = _swapped(f.value)
            if sw is not None:
                changed.append((rule.field, f.value, sw.isoformat()))
                f.value, f.confidence = sw.isoformat(), max(f.confidence, LEARNED_CONFIDENCE)
                hits += 1
        elif rule.field.startswith("items."):
            sub = rule.field.split(".", 1)[1]
            for i, item in enumerate(ex.items):
                f = getattr(item, sub)
                if format_value(f.value).strip() == rule.wrong:
                    changed.append((f"items[{i}].{sub}", rule.wrong, rule.right))
                    f.value, f.confidence = rule.right, max(f.confidence, LEARNED_CONFIDENCE)
                    hits += 1
        elif rule.field in LEARNABLE_FIELDS:
            f = getattr(ex, rule.field)
            if format_value(f.value).strip() == rule.wrong:
                changed.append((rule.field, rule.wrong, rule.right))
                f.value, f.confidence = rule.right, max(f.confidence, LEARNED_CONFIDENCE)
                hits += 1
        if hits:
            rule.applied += 1
    return changed


def describe_key(key: str) -> str:
    return key.split(":", 1)[1] if ":" in key else key
