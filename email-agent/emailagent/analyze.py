"""E-posta analizi: maskeleme -> LLM -> güvenlik ağı -> insan gerekir mi kararı."""

from __future__ import annotations

import logging
import re

from shared.llm import LLMClient, get_llm
from shared.masking import MaskingFilter, mask_pii_counted
from shared.usage import capture, estimate_cost

from . import mock_llm  # noqa: F401  (LLM_PROVIDER=mock için mock işleyiciyi kaydeder)
from .guard import guard_draft, placeholders
from .prompts import SYSTEM_PROMPT, build_user_message
from .rag import Retriever, get_default_retriever
from .schemas import AnalyzeRequest, AnalyzeResponse, Entities, LLMAnalysis, SourceRef, UsageInfo

log = logging.getLogger("emailagent")
log.addFilter(MaskingFilter())

NEEDS_HUMAN_THRESHOLD = 0.70
RAG_TOP_K = 3
_MASK_TOKEN = re.compile(r"\[(?:IBAN|TELEFON|TCKN|E-POSTA)\]")


def sender_display_name(sender: str | None) -> str:
    """'Ad Soyad <a@b.example>' -> 'Ad Soyad'; ad yoksa 'Bilinmiyor'."""
    if not sender:
        return "Bilinmiyor"
    name = sender.split("<")[0].strip().strip('"')
    return name or "Bilinmiyor"


def _clean_entities(entities: Entities) -> Entities:
    """Maskeleme yer tutucularını ve tekrarları temizler."""

    def clean(values: list[str]) -> list[str]:
        out = [v.strip() for v in values if v and not _MASK_TOKEN.search(v)]
        return list(dict.fromkeys(out))

    return Entities(**{k: clean(v) for k, v in entities.model_dump().items()})


def analyze_email(
    req: AnalyzeRequest,
    llm: LLMClient | None = None,
    retriever: Retriever | None = None,
    use_rag: bool = True,
) -> AnalyzeResponse:
    """``use_rag=False`` bilgi tabanını kapatır (RAG'li/RAG'siz karşılaştırma ve eval için)."""
    llm = llm or get_llm()
    if use_rag and retriever is None:
        retriever = get_default_retriever()
    if not use_rag:
        retriever = None
    subject, c1 = mask_pii_counted(req.subject)
    body, c2 = mask_pii_counted(req.body)
    masked: dict[str, int] = {}
    for counts in (c1, c2):
        for key, n in counts.items():
            masked[key] = masked.get(key, 0) + n

    # Arama, maskelenmiş metin üzerinde yapılır; kişisel veri embedding servisine de gitmez.
    hits = retriever.search(f"{subject}\n{body}", k=RAG_TOP_K) if retriever else []
    user = build_user_message(
        sender_display_name(req.sender),
        subject,
        body,
        req.attachments,
        context=[h.chunk.as_context() for h in hits],
    )
    with capture() as used:
        result: LLMAnalysis = llm.complete(system=SYSTEM_PROMPT, user=user, schema=LLMAnalysis)

    # Yalnızca aramanın gerçekten getirdiği parçalara atıf geçerlidir (model kimlik uyduramaz).
    retrieved = {h.chunk.id: h.chunk for h in hits}
    cited = [retrieved[i] for i in dict.fromkeys(result.sources_used) if i in retrieved]

    # Güvenlik ağı: taslaktaki rakamlar e-postada VEYA atıf yapılan politika parçalarında geçmeli.
    # Atıf yapmadan bilgi tabanından rakam kullanan taslak yer tutucuya çevrilir.
    source_text = "\n".join([subject, body, *(c.text for c in cited)])
    draft = "" if result.category == "spam" else result.draft_reply.strip()
    draft, changed = guard_draft(draft, source_text)

    reasons: list[str] = []
    if result.confidence < NEEDS_HUMAN_THRESHOLD:
        reasons.append("dusuk_guven")
    if result.secondary_category:
        reasons.append("iki_konu")
    if result.category == "sikayet" and result.priority == "acil":
        reasons.append("kizgin_musteri")
    if changed:
        reasons.append("taslakta_dogrulanamayan_bilgi")

    log.info(
        "e-posta analiz edildi: kategori=%s güven=%.2f insan=%s",
        result.category,
        result.confidence,
        bool(reasons),
    )
    return AnalyzeResponse(
        category=result.category,
        confidence=round(result.confidence, 4),
        secondary_category=result.secondary_category,
        priority=result.priority,
        summary=result.summary.strip(),
        entities=_clean_entities(result.entities),
        suggested_action=result.suggested_action.strip(),
        draft_reply=draft,
        language=result.language,
        needs_human=bool(reasons),
        needs_human_reasons=reasons,
        draft_placeholders=placeholders(draft),
        pii_masked=masked,
        has_attachments=bool(req.attachments),
        provider=llm.name,
        sources=[SourceRef(id=c.id, title=c.title, text=c.text) for c in cited],
        rag_mode=retriever.mode if retriever else "off",
        usage=UsageInfo(
            model=str(getattr(llm, "model", llm.name)),
            input_tokens=used.input_tokens,
            output_tokens=used.output_tokens,
            seconds=round(used.seconds, 3),
            calls=used.calls,
            measured=used.measured,
            cost_usd=estimate_cost(used),
        ),
    )
