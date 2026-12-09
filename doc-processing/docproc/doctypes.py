# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Belge türleri: yerleşik üç tür + ayar dosyasıyla (TOML) kod yazmadan eklenenler.

Çıkarım şeması (``Extraction``) sabittir; yeni bir tür, mevcut alanlardan hangilerinin zorunlu olduğunu,
fatura toplam kontrollerinin uygulanıp uygulanmayacağını ve modele verilecek kısa tanımı belirler.
``DOC_TYPES_FILE`` ortam değişkeni bir TOML dosyasını gösterir (örnek: ``belge_turleri.example.toml``)::

    [[tur]]
    kod = "purchase_order"
    ad = "Sipariş formu"
    ad_en = "Purchase order"
    aciklama = "Alıcının satıcıya verdiği sipariş"
    zorunlu = ["document_number", "issue_date", "seller_name", "buyer_name", "currency", "total_amount"]
    toplam_kontrolu = true
    vade_takibi = false
    anahtar_kelimeler = ["PURCHASE ORDER", "SİPARİŞ FORMU"]

Aynı ``kod`` ile yerleşik bir tür yazılırsa onun ayarları değişir (ör. zorunlu alanlar).
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .schemas import SCALAR_FIELDS


class DocTypeConfigError(ValueError):
    """Belge türü ayar dosyası okunamadı veya geçersiz."""


@dataclass(frozen=True)
class DocTypeDef:
    code: str
    label: str
    label_en: str
    description: str = ""
    required: tuple[str, ...] = ()
    totals_check: bool = False  # kalem × fiyat, ara toplam ve KDV kontrolleri
    due_tracking: bool = False  # ödeme vadesi "yaklaşan vadeler" ve bildirimlere girer
    keywords: tuple[str, ...] = ()  # mock sağlayıcının türü tanıması için (gerçek model tanımı kullanır)
    builtin: bool = False
    extra: dict = field(default_factory=dict, compare=False)


BUILTIN: tuple[DocTypeDef, ...] = (
    DocTypeDef(
        "commercial_invoice", "Ticari fatura", "Commercial invoice",
        "satıcının kestiği, ödemesi istenen ticari fatura",
        ("document_number", "issue_date", "seller_name", "seller_tax_id", "buyer_name",
         "currency", "incoterms", "subtotal", "total_amount", "payment_due_date"),
        totals_check=True, due_tracking=True,
        keywords=("COMMERCIAL INVOICE", "TİCARİ FATURA"), builtin=True,
    ),
    DocTypeDef(
        "proforma_invoice", "Proforma fatura", "Proforma invoice",
        "sipariş öncesi teklif niteliğinde proforma fatura",
        ("document_number", "issue_date", "seller_name", "seller_tax_id", "buyer_name",
         "currency", "incoterms", "subtotal", "total_amount"),
        totals_check=True, due_tracking=True, keywords=("PROFORMA",), builtin=True,
    ),
    DocTypeDef(
        "packing_list", "Packing list", "Packing list",
        "sevkiyattaki koli, ağırlık ve ürün listesi (çeki listesi)",
        ("document_number", "issue_date", "seller_name", "buyer_name",
         "gross_weight_kg", "net_weight_kg", "package_count"),
        keywords=("PACKING LIST", "ÇEKİ LİSTESİ"), builtin=True,
    ),
)  # fmt: skip

_BUILTIN_DETECT_ORDER = ["proforma_invoice", "packing_list", "commercial_invoice"]
_CODE_RE = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
_ALLOWED_KEYS = {
    "kod", "ad", "ad_en", "aciklama", "zorunlu", "toplam_kontrolu", "vade_takibi", "anahtar_kelimeler",
}  # fmt: skip


def _str_list(value, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise DocTypeConfigError(f"{where}: metin listesi olmalı.")
    return tuple(v.strip() for v in value)


def parse(text: str, source: str = "ayar dosyası") -> list[DocTypeDef]:
    """TOML metnini okur; yerleşik türlerle birleştirilmiş tam listeyi döndürür."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise DocTypeConfigError(f"{source} okunamadı: {exc}") from exc
    entries = data.get("tur", [])
    if not isinstance(entries, list):
        raise DocTypeConfigError(f"{source}: [[tur]] tabloları bekleniyordu.")
    by_code = {d.code: d for d in BUILTIN}
    order = [d.code for d in BUILTIN]
    for i, e in enumerate(entries, 1):
        where = f"{source}, {i}. tür"
        if not isinstance(e, dict):
            raise DocTypeConfigError(f"{where}: tablo olmalı.")
        unknown = set(e) - _ALLOWED_KEYS
        if unknown:
            raise DocTypeConfigError(f"{where}: bilinmeyen anahtar(lar): {', '.join(sorted(unknown))}.")
        code = str(e.get("kod", "")).strip()
        if not _CODE_RE.match(code):
            raise DocTypeConfigError(
                f"{where}: 'kod' küçük harf, rakam ve alt çizgiden oluşmalı (3-41 karakter): {code!r}."
            )
        base = by_code.get(code)
        required = _str_list(e["zorunlu"], f"{where} 'zorunlu'") if "zorunlu" in e else None
        if required is not None:
            bad = [r for r in required if r not in SCALAR_FIELDS]
            if bad:
                raise DocTypeConfigError(
                    f"{where}: bilinmeyen alan(lar): {', '.join(bad)}. Geçerli alanlar: {', '.join(SCALAR_FIELDS)}."
                )
        label = str(e.get("ad") or (base.label if base else "")).strip()
        if not label:
            raise DocTypeConfigError(f"{where}: 'ad' (görünen ad) gerekli.")
        for key in ("toplam_kontrolu", "vade_takibi"):
            if key in e and not isinstance(e[key], bool):
                raise DocTypeConfigError(f"{where}: '{key}' true veya false olmalı.")
        by_code[code] = DocTypeDef(
            code=code,
            label=label,
            label_en=str(e.get("ad_en") or (base.label_en if base else label)).strip(),
            description=str(e.get("aciklama") or (base.description if base else "")).strip(),
            required=required if required is not None else (base.required if base else ()),
            totals_check=e.get("toplam_kontrolu", base.totals_check if base else False),
            due_tracking=e.get("vade_takibi", base.due_tracking if base else False),
            keywords=(
                _str_list(e["anahtar_kelimeler"], f"{where} 'anahtar_kelimeler'")
                if "anahtar_kelimeler" in e
                else (base.keywords if base else ())
            ),
            builtin=base is not None,
        )
        if code not in order:
            order.append(code)
    return [by_code[c] for c in order]


class Registry:
    """Etkin belge türleri. Uygulama genelinde tek örnek (``REGISTRY``), ``load`` ile yenilenir."""

    def __init__(self, types: list[DocTypeDef] | None = None, source: str | None = None):
        self.set(types or list(BUILTIN), source)

    def set(self, types: list[DocTypeDef], source: str | None = None) -> None:
        self.types = list(types)
        self.by_code = {d.code: d for d in self.types}
        self.source = source

    def load(self, path: str | Path | None) -> None:
        if not path:
            self.set(list(BUILTIN), None)
            return
        p = Path(path)
        if not p.is_file():
            raise DocTypeConfigError(f"Belge türü dosyası bulunamadı: {p}")
        self.set(parse(p.read_text(encoding="utf-8"), p.name), str(p))

    def get(self, code: str | None) -> DocTypeDef | None:
        return self.by_code.get(code or "")

    def required(self, code: str | None) -> list[str]:
        d = self.get(code)
        return list(d.required) if d else []

    def labels(self, lang: str = "tr") -> dict[str, str]:
        return {d.code: (d.label_en if lang == "en" else d.label) for d in self.types}

    def label(self, code: str | None, lang: str = "tr") -> str:
        d = self.get(code)
        if d is None:
            return code or "—"
        return d.label_en if lang == "en" else d.label

    def due_codes(self) -> list[str]:
        return [d.code for d in self.types if d.due_tracking]

    def prompt_line(self) -> str:
        parts = [f"{d.code} ({d.description})" if d.description else d.code for d in self.types]
        return "- document_type şunlardan biri: " + "; ".join(parts) + "."

    def detect(self, text: str) -> str | None:
        """Anahtar kelimeyle tür tahmini (mock sağlayıcı). Yerleşikler önce, sonra eklenenler; ilk eşleşme."""
        upper = text.upper()
        custom = [d for d in self.types if not d.builtin]
        builtin = sorted(
            (d for d in self.types if d.builtin), key=lambda d: _BUILTIN_DETECT_ORDER.index(d.code)
        )
        # Eklenen türler önce: "SATIN ALMA SİPARİŞİ" gibi bir başlık, yerleşik bir anahtar kelimeyi de
        # içerebilir; daha özel olan kazanır. Yerleşiklerde proforma, "INVOICE" geçen faturadan önce denenir.
        for d in custom + builtin:
            if any(k.upper() in upper for k in d.keywords):
                return d.code
        return None


REGISTRY = Registry()


def load_from_env() -> None:
    REGISTRY.load(os.environ.get("DOC_TYPES_FILE") or None)
