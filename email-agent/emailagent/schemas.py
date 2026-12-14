"""E-posta ajanı şemaları: servis girdisi, LLM'den beklenen çıktı ve servis yanıtı.

Alan adları ve kategori değerleri ASCII'dir (LLM'lerin katı JSON şeması ve entegrasyonlar için).
Kullanıcıya dönük metinler (özet, önerilen aksiyon, yanıt taslağı) Türkçe/gönderenin dilindedir.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "teklif_talebi", "siparis", "sevkiyat_gumruk", "odeme_finans", "sikayet", "bilgi", "bildirim", "spam"
]
Priority = Literal["acil", "normal", "düşük"]
Language = Literal["tr", "en"]

CATEGORIES: tuple[str, ...] = Category.__args__  # type: ignore[attr-defined]
NO_REPLY = ("bildirim", "spam")  # yanıt taslağı yazılmayan kategoriler


class CompanyInfo(BaseModel):
    """Şirket bilgisi (ilk kurulumda girilir): yapay zekâ şirketi tanır, yanıtı şirket adıyla imzalar."""

    name: str = Field(default="", max_length=120)
    about: str = Field(default="", max_length=600)  # ne iş yapıyoruz
    sender_name: str = Field(default="", max_length=80)  # imzadaki kişi
    sender_title: str = Field(default="", max_length=80)
    sender_email: str = Field(default="", max_length=200)

    @property
    def signature(self) -> str:
        parts = [p for p in (self.sender_name, self.sender_title, self.name) if p]
        return " / ".join(parts)


class AnalyzeRequest(BaseModel):
    subject: str = Field(max_length=500)
    body: str = Field(max_length=20_000)  # düz metin (text/plain)
    html: str | None = Field(
        default=None, max_length=200_000
    )  # HTML kısmı; varsa modele HTML'in GÖRÜNEN metni verilir
    sender: str | None = Field(default=None, max_length=300)  # "Ad Soyad <adres@alanadi>"
    received_at: str | None = None
    message_id: str | None = Field(default=None, max_length=300)
    attachments: list[str] = Field(default_factory=list, max_length=20)  # yalnızca dosya adları
    account: str | None = Field(default=None, max_length=300)  # yanıtı yazacak hesap (üslup profili için)
    company: CompanyInfo | None = None  # yoksa örnek (demo) şirket metni kullanılır


class Entities(BaseModel):
    firma: list[str]
    urun: list[str]
    miktar: list[str]
    tarih: list[str]
    siparis_no: list[str]


class LLMAnalysis(BaseModel):
    """LLM'den istenen yapılandırılmış sonuç (e-posta başına bir tane)."""

    category: Category
    confidence: float = Field(ge=0.0, le=1.0)
    secondary_category: Category | None  # e-posta ikinci bir konuya da değiniyorsa
    priority: Priority
    summary: str
    entities: Entities
    suggested_action: str
    draft_reply: str
    language: Language
    sources_used: list[str] = Field(default_factory=list)  # yanıtta kullanılan bilgi tabanı parça kimlikleri
    injection_suspected: bool = False  # e-posta modelin davranışını değiştirmeye çalışıyor mu


class SourceRef(BaseModel):
    """Yanıt taslağının dayandığı bilgi tabanı parçası."""

    id: str  # ör. "iade-ve-hasar#1"
    title: str
    text: str = ""  # parçanın metni; insan taslağı kaynakla karşılaştırabilsin diye saklanır


class UsageInfo(BaseModel):
    """Bu e-postanın analizi için yapılan LLM çağrılarının ölçümü (embedding çağrıları dahil değildir)."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    calls: int = 0
    measured: bool = False  # sağlayıcı token sayısını bildirdi mi (mock bildirmez)
    cost_usd: float | None = None  # yalnızca LLM_PRICE_* ayarlıysa; ücretsiz katmanda "liste fiyatı eşdeğeri"


class AnalyzeResponse(BaseModel):
    category: Category
    confidence: float
    secondary_category: Category | None
    priority: Priority
    summary: str
    entities: Entities
    suggested_action: str
    draft_reply: str
    language: Language
    needs_human: bool
    needs_human_reasons: list[str]
    draft_placeholders: list[str]  # taslakta insan onayı bekleyen "[ONAY GEREKLİ: ...]" alanları
    pii_masked: dict[str, int]  # LLM'e gitmeden önce maskelenen kişisel veri sayıları
    has_attachments: bool
    provider: str
    sources: list[SourceRef] = Field(default_factory=list)  # taslağın dayandığı bilgi tabanı parçaları
    rag_mode: str = "off"  # off | keyword | hybrid
    usage: UsageInfo | None = None
    style_applied: bool = False  # taslak kullanıcının öğrenilmiş üslubuyla yazıldı
    draft_only: bool = True  # sistem e-posta göndermez, yalnızca taslak üretir


class StyleSampleIn(BaseModel):
    """Kullanıcının gönderdiği bir yanıt: yalnızca biçimi çıkarılır, gövde saklanmaz."""

    owner: str = Field(min_length=3, max_length=300)
    message_id: str = Field(min_length=1, max_length=300)
    to: str = Field(min_length=3, max_length=500)  # "Ad Soyad <adres@alanadi>"
    subject: str = Field(default="", max_length=500)
    body: str = Field(default="", max_length=20_000)
    html: str | None = Field(default=None, max_length=200_000)
    sent_at: str | None = None


class KnowledgeIn(BaseModel):
    """Bilgi tabanı maddesi: kısa başlık + serbest metin (ör. 'Ödeme vadesi' / '60 gün ...')."""

    title: str = Field(min_length=2, max_length=120)
    body: str = Field(min_length=5, max_length=4000)


class StyleSettingsIn(BaseModel):
    """Üslup ayarı. Dolu alan öğrenilenin yerine her zaman kullanılır; boş = öğrenileni kullan."""

    owner: str = Field(min_length=3, max_length=300)
    enabled: bool = True
    greeting_override: str | None = Field(default=None, max_length=300)
    closing_override: str | None = Field(default=None, max_length=300)
    signature_override: str | None = Field(default=None, max_length=600)


class ProcessRequest(AnalyzeRequest):
    """n8n'in gönderdiği e-posta: analiz edilir, kaydedilir, taslak oluşturulur (gönderilmez)."""

    message_id: str = Field(min_length=1, max_length=300)  # aynı e-posta iki kez işlenmez
    mailpit_id: str | None = Field(default=None, max_length=100)


class ProcessResponse(BaseModel):
    email_id: int
    mailpit_id: str | None  # n8n ek akışı için geri döndürülür
    duplicate: bool  # bu message_id daha önce işlendiyse True; kayıt değişmez
    analysis: AnalyzeResponse | None  # yinelenen e-postada yeniden analiz yapılmaz
    draft_id: int | None
    draft_path: str | None
    has_pdf_attachments: bool


class AttachmentResult(BaseModel):
    filename: str = Field(max_length=300)
    document_id: int | None = None
    document_status: str | None = Field(default=None, max_length=50)
    needs_review: bool | None = None


class ErrorReport(BaseModel):
    workflow: str = Field(max_length=200)
    node: str | None = Field(default=None, max_length=200)
    message: str = Field(max_length=2000)


class DraftUpdate(BaseModel):
    """Panelden düzenlenen yanıt taslağı. Gönderim yine insan tarafından e-posta programından yapılır."""

    body: str = Field(min_length=1, max_length=10_000)


class DraftStatus(BaseModel):
    status: Literal["taslak", "onaylandi"]  # onaylandi = gönderime hazır; sistem yine göndermez
