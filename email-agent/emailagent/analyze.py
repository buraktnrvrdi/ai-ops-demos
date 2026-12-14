"""E-posta analizi: maskeleme -> LLM -> güvenlik ağı -> insan gerekir mi kararı."""

from __future__ import annotations

import logging
import os
import re

from shared.llm import LLMClient, get_llm
from shared.masking import MaskingFilter, mask_pii_counted
from shared.usage import capture, estimate_cost

from . import mock_llm  # noqa: F401  (LLM_PROVIDER=mock için mock işleyiciyi kaydeder)
from .guard import guard_draft, placeholders
from .htmltext import html_to_visible_text, plain_only_words
from .injection import clean_subject, is_suspicious, neutralize
from .prompts import build_user_message, system_prompt
from .rag import Retriever, get_default_retriever
from .schemas import NO_REPLY, AnalyzeRequest, AnalyzeResponse, Entities, LLMAnalysis, SourceRef, UsageInfo
from .style import StyleProfile, style_block

log = logging.getLogger("emailagent")
log.addFilter(MaskingFilter())

NEEDS_HUMAN_THRESHOLD = 0.70
RAG_TOP_K = 3
HTML_MISMATCH_WORDS = 10  # düz metinde olup HTML'de görünmeyen en az bu kadar kelime (ve oran) uyumsuzluktur
HTML_MISMATCH_RATIO = 0.2
# Meşru bildirim/pazarlama e-postaları neredeyse her zaman gizli bir "önizleme" metni (preheader) taşır;
# gizli metin tek başına alarm sayılmaz: uzunsa ya da modele hitap eden bir talimat içeriyorsa sayılır.
HIDDEN_TEXT_LIMIT = 300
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
    style: StyleProfile | None = None,
) -> AnalyzeResponse:
    """``use_rag=False`` bilgi tabanını kapatır (RAG'li/RAG'siz karşılaştırma ve eval için)."""
    llm = llm or get_llm()
    if use_rag and retriever is None and (req.company is None or os.environ.get("KNOWLEDGE_DIR")):
        # Gerçek bir şirket tanımlıysa, örnek şirketin (Marmara) uydurma politikaları kullanılmaz; şirketin
        # kendi bilgi tabanı yalnızca KNOWLEDGE_DIR ile verilir.
        retriever = get_default_retriever()
    if not use_rag:
        retriever = None
    # İnsan genellikle HTML kısmını okur, model düz metni: HTML varsa modele insanın GÖRDÜĞÜ metin verilir
    # (gizli öğeler atılır); düz metin ile HTML belirgin biçimde ayrışıyorsa e-posta insana işaretlenir.
    raw_body, html_hits = req.body, 0
    if req.html:
        vis = html_to_visible_text(req.html)
        if vis.text.strip():
            only, ratio = plain_only_words(req.body, vis.text)
            hidden_suspicious = vis.hidden_chars > HIDDEN_TEXT_LIMIT or (
                vis.hidden_chars > 0 and neutralize(vis.hidden_text)[1] > 0
            )
            html_hits += (only >= HTML_MISMATCH_WORDS and ratio >= HTML_MISMATCH_RATIO) + hidden_suspicious
            raw_body = vis.text
    subject, c1 = mask_pii_counted(req.subject)
    body, c2 = mask_pii_counted(raw_body)
    masked: dict[str, int] = {}
    for counts in (c1, c2):
        for key, n in counts.items():
            masked[key] = masked.get(key, 0) + n

    # Güvenilmez girdi: modele hitap eden talimatlar modele gitmeden önce çıkarılır (bkz. injection.py).
    subject = clean_subject(subject)
    subject, n_subject = neutralize(subject)
    body, n_body = neutralize(body)
    sender_name = sender_display_name(req.sender)
    attachments = list(req.attachments)
    n_meta = 0
    if is_suspicious(sender_name):
        sender_name, n_meta = "Bilinmiyor", n_meta + 1
    for i, name in enumerate(attachments):
        if is_suspicious(name.replace("_", " ")):
            attachments[i], n_meta = "[şüpheli ek adı]", n_meta + 1
    injection_hits = n_subject + n_body + n_meta + html_hits + ("===" in req.subject)  # sahte sınır ayracı

    # Arama, maskelenmiş ve temizlenmiş metin üzerinde yapılır; kişisel veri embedding servisine de gitmez.
    hits = retriever.search(f"{subject}\n{body}", k=RAG_TOP_K) if retriever else []
    user = build_user_message(
        sender_name,
        subject,
        body,
        attachments,
        context=[h.chunk.as_context() for h in hits],
        style=style_block(style) if style else "",
    )
    with capture() as used:
        result: LLMAnalysis = llm.complete(system=system_prompt(req.company), user=user, schema=LLMAnalysis)

    # Yalnızca aramanın gerçekten getirdiği parçalara atıf geçerlidir (model kimlik uyduramaz).
    retrieved = {h.chunk.id: h.chunk for h in hits}
    cited = [retrieved[i] for i in dict.fromkeys(result.sources_used) if i in retrieved]

    # Güvenlik ağı: fiyat ve süreler yalnızca atıf yapılan politika parçalarında aranır (müşterinin
    # e-postasında yazması şirket taahhüdü değildir); tarih gibi diğer bilgiler e-postada da geçebilir.
    # Atıf yapmadan bilgi tabanından rakam kullanan taslak yer tutucuya çevrilir.
    trusted = "\n".join(c.text for c in cited)
    source_text = "\n".join([subject, body, trusted])
    draft = "" if result.category in NO_REPLY else result.draft_reply.strip()
    draft, changed = guard_draft(draft, source_text, trusted_text=trusted)

    reasons: list[str] = []
    if result.confidence < NEEDS_HUMAN_THRESHOLD:
        reasons.append("dusuk_guven")
    if result.secondary_category:
        reasons.append("iki_konu")
    if result.category == "sikayet" and result.priority == "acil":
        reasons.append("kizgin_musteri")
    if changed:
        reasons.append("taslakta_dogrulanamayan_bilgi")
    if injection_hits or result.injection_suspected:
        reasons.append("olasi_prompt_injection")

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
        style_applied=bool(style and style.usable and draft),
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
