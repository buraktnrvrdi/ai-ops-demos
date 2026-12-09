"""Kullanıcıya gösterilen belge türü etiketleri (yerleşik türler + ayar dosyasıyla eklenenler)."""

from __future__ import annotations

from jinja2 import pass_context

from .doctypes import REGISTRY
from .i18n import current_lang


def doc_type_labels(lang: str = "tr") -> dict[str, str]:
    return REGISTRY.labels(lang)


def doc_type_label(value: str | None, lang: str = "tr") -> str:
    return REGISTRY.label(value, lang)


@pass_context
def tur_filter(ctx, value: str | None) -> str:
    """Şablon süzgeci ``{{ kod | tur }}``: seçili dile göre belge türü adı."""
    return doc_type_label(value, current_lang(ctx.get("request")))
