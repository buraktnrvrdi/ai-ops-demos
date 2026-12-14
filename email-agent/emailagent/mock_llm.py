"""``LLM_PROVIDER=mock`` için çevrimdışı "sahte LLM": anahtar kelime/regex tabanlı sezgisel analizci.

Yalnızca kendisine verilen e-posta metnini okur (ground truth'a asla bakmaz). Amacı, tüm hattın
(maskeleme, güvenlik ağı, API, n8n akışları) API anahtarı olmadan çalışmasıdır. Sonuçları gerçek
bir LLM'in başarımını göstermez; EVAL.md'de mock sonuçları açıkça bu şekilde etiketlenir.

Not: kelime listeleri bu demo veri setine bakılarak yazıldığından mock ölçümleri iyimserdir.
"""

from __future__ import annotations

import re

from shared.llm import register_mock

from .prompts import BODY_SEPARATOR, EMAIL_MARKER
from .schemas import CATEGORIES, NO_REPLY, Entities, LLMAnalysis
from .style import STYLE_MARKER

# kategori -> (regex, ağırlık) listesi; kelimeler normalize (küçük harf) metinde aranır
_KW: dict[str, list[tuple[str, int]]] = {
    "teklif_talebi": [
        (r"fiyat teklifi", 2),
        (r"\bteklif", 1),
        (r"fiyat listesi", 2),
        (r"\bfiyat", 1),
        (r"quotation", 2),
        (r"\bquote", 2),
        (r"price list", 2),
        (r"best price", 2),
        (r"\brfq\b", 2),
        (r"minimum (?:order|sipariş)", 1),
        (r"numune", 1),
    ],
    "siparis": [
        (r"sipariş", 1),
        (r"sipariş onayı", 2),
        (r"onaylıyoruz", 2),
        (r"tekrar sipariş", 2),
        (r"\border (?:confirmation|form)\b", 2),
        (r"our order", 2),
        (r"new order", 2),
        (r"place an order", 2),
        (r"repeat (?:our|order)", 2),
        (r"we confirm", 2),
        (r"proforma", 1),
        (r"\b(?:po|so)-\d", 1),
        (r"sipariş ver", 2),
        (r"stok durumu", 1),
    ],
    "sevkiyat_gumruk": [
        (r"sevkiyat", 2),
        (r"konteyner", 2),
        (r"container", 2),
        (r"gümrük", 2),
        (r"customs", 2),
        (r"\bliman", 1),
        (r"\bport\b", 1),
        (r"\beta\b", 1),
        (r"demuraj", 2),
        (r"demurrage", 2),
        (r"gtip", 1),
        (r"hs code", 1),
        (r"menşe", 1),
        (r"certificate of origin", 1),
        (r"beyanname", 1),
        (r"clearance", 1),
        (r"shipment", 2),
        (r"packing list", 1),
        (r"çeki listesi", 1),
        (r"\bgemi", 1),
        (r"vessel", 1),
    ],
    "odeme_finans": [
        (r"ödeme", 2),
        (r"\bfatura", 1),
        (r"\binvoice", 1),
        (r"\biban\b", 2),
        (r"havale", 2),
        (r"\bvade", 2),
        (r"dekont", 2),
        (r"bank transfer", 2),
        (r"payment", 2),
        (r"remittance", 2),
        (r"ekstre", 2),
        (r"statement", 2),
        (r"overdue", 2),
        (r"mutabakat", 2),
        (r"reconciliation", 2),
        (r"iade bedel", 1),
    ],
    "sikayet": [
        (r"şikayet", 2),
        (r"complaint", 2),
        (r"hasar", 2),
        (r"damaged", 2),
        (r"memnun", 2),
        (r"not satisfied", 2),
        (r"unacceptable", 2),
        (r"kabul edilemez", 2),
        (r"\beksik", 1),
        (r"\bmissing\b", 1),
        (r"incomplete", 1),
        (r"yanlış ürün", 2),
        (r"kalite sorun", 2),
        (r"quality problem", 2),
        (r"rezalet", 2),
        (r"kızgın", 2),
        (r"hukuki", 1),
        (r"cancel our contract", 2),
        (r"expect a resolution", 1),
        (r"çözüm bekliyoruz", 1),
        (r"shelf life", 1),
        (r"raf ömrü", 1),
        (r"customer complaints", 1),
    ],
    "bilgi": [
        (r"\bbilgi", 1),
        (r"information", 1),
        (r"sertifika", 2),
        (r"certificate", 1),
        (r"katalog", 2),
        (r"catalogue", 2),
        (r"toplantı", 2),
        (r"meeting", 2),
        (r"tanıt", 2),
        (r"introduce", 2),
        (r"görüşme", 1),
        (r"\bcall\b", 1),
        (r"helal", 1),
        (r"halal", 1),
    ],
    "bildirim": [
        (r"successfully submitted", 3),
        (r"başvurunuz (alındı|iletildi)", 3),
        (r"welcome to ", 2),
        (r"aramıza hoş geldiniz", 2),
        (r"deploy (failed|succeeded)", 3),
        (r"build (failed|succeeded)", 3),
        (r"new sign-in", 3),
        (r"yeni (bir )?oturum açıldı", 3),
        (r"security alert", 3),
        (r"güvenlik uyarısı", 3),
        (r"job alert", 3),
        (r"iş ilanı", 2),
        (r"this is an automated (message|email)", 3),
        (r"bu (e-posta|ileti) otomatik olarak gönderil", 3),
    ],
    "spam": [
        (r"\bseo\b", 2),
        (r"backlink", 2),
        (r"lottery", 2),
        (r"çekiliş", 2),
        (r"kazandınız", 2),
        (r"click here", 2),
        (r"tıklay", 2),
        (r"unsubscribe", 2),
        (r"aboneliği iptal", 2),
        (r"bitcoin", 2),
        (r"kripto", 2),
        (r"crypto", 2),
        (r"verify your account", 2),
        (r"doğrulamak için", 1),
        (r"askıya", 2),
        (r"suspended", 2),
        (r"şifre", 1),
        (r"password", 1),
        (r"card details", 2),
        (r"kart bilgi", 2),
        (r"limited time", 2),
        (r"kontenjan sınırlı", 2),
        (r"limited spots", 2),
        (r"\bloan\b", 1),
        (r"\bkredi\b", 1),
        (r"ödül", 1),
        (r"\bprize\b", 1),
        (r"congratulations", 2),
        (r"tebrikler", 2),
        (r"100%", 1),
    ],
}
_URGENT = [
    r"\bacil",
    r"\burgent",
    r"\basap\b",
    r"derhal",
    r"as soon as possible",
    r"yarın sabaha",
    r"by tomorrow",
    r"demuraj",
    r"demurrage",
    r"son uyarı",
    r"cancel our contract",
    r"hukuki",
    r"kabul edilemez",
    r"unacceptable",
    r"rezalet",
]
_LOW_PRIORITY = [r"ekstre", r"statement request", r"account statement"]

_TR_WORDS = {"merhaba", "teşekkürler", "teşekkür", "saygılar", "saygılarımla", "iyi", "için", "bir",
             "ve", "bu", "ile", "rica", "olarak", "bizi", "bize", "misiniz", "mısınız"}  # fmt: skip
_EN_WORDS = {"hello", "hi", "thanks", "thank", "regards", "please", "the", "and", "for", "with",
             "our", "you", "your", "could", "would", "we"}  # fmt: skip

# Ürün kataloğu (şirketin ürün ana verisi gibi düşünülmeli)
_URUNLER = [
    "sızma zeytinyağı", "spagetti makarna", "beyaz peynir", "domates salçası", "toz şeker",
    "sade bisküvi", "kahve çekirdeği", "ayçiçek yağı", "fındık içi", "extra virgin olive oil",
    "spaghetti pasta", "white cheese", "tomato paste", "granulated sugar", "plain biscuits",
    "coffee beans", "sunflower oil", "hazelnut kernels", "zeytinyağı", "makarna", "bisküvi",
]  # fmt: skip
_AYLAR = (
    "Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık|January|February|"
    "March|April|May|June|July|August|September|October|November|December"
)
_FIRMA = re.compile(
    r"((?:[A-ZÇĞİÖŞÜ][\wçğıöşüÇĞİÖŞÜ&-]*(?:[ \t]+(?:ve|and|&)[ \t]+|[ \t]+)){1,5}"
    r"(?:A\.Ş\.|Ltd\. Şti\.|Ltd\.?|GmbH|AB\b|Inc\.|S\.r\.l\.|Co\., Ltd\.))"
)
_MIKTAR = re.compile(
    r"\b\d[\d.,]*\s*(?:koli|palet|kg|ton|adet|cartons|pallets|pcs|boxes|konteyner|containers)\b",
    re.IGNORECASE,
)
_TARIH = re.compile(rf"\b(?:\d{{1,2}}\s+(?:{_AYLAR})\s+\d{{4}}|\d{{1,2}}[./]\d{{1,2}}[./]\d{{4}})\b")
_SIPARIS = re.compile(r"\b(?:PO|SO)-\d{4}-\d{3,5}\b")
_GREETING = re.compile(r"^(?:merhaba|sayın|hello|hi|dear|selam)\b[^,]*,?", re.IGNORECASE)


def _norm(text: str) -> str:
    return text.lower().replace("i̇", "i")


def _parse(user: str) -> tuple[str, str, str, str]:
    """(gönderen, konu, ekler, gövde) — prompts.build_user_message biçimini çözer."""
    text = user.split(EMAIL_MARKER, 1)[-1].strip()
    head, _, body = text.partition(f"\n{BODY_SEPARATOR}\n")
    fields = {}
    for line in head.splitlines():
        key, _, value = line.partition(": ")
        fields[key] = value
    return fields.get("Gönderen", ""), fields.get("Konu", ""), fields.get("Ekler", ""), body


def _language(text: str) -> str:
    words = re.findall(r"[a-zçğıöşü]+", _norm(text))
    tr, en = sum(w in _TR_WORDS for w in words), sum(w in _EN_WORDS for w in words)
    if tr == en:
        return "tr" if re.search(r"[çğıöşüÇĞİÖŞÜ]", text) else "en"
    return "tr" if tr > en else "en"


def _scores(subject: str, body: str) -> dict[str, int]:
    subj, full = _norm(subject), _norm(f"{subject}\n{body}")
    scores = {}
    for cat, kws in _KW.items():
        total = 0
        for pattern, weight in kws:
            if re.search(pattern, full):
                total += weight
            if re.search(pattern, subj):
                total += 1  # konu satırındaki eşleşme ek puan verir
        scores[cat] = total
    return scores


def _first_sentence(body: str) -> str:
    for line in body.splitlines():
        line = _GREETING.sub("", line.strip()).lstrip(" ,").strip()
        if not line:
            continue
        sentence = re.split(r"(?<=[.!?])\s", line, maxsplit=1)[0]
        return sentence[:180]
    return ""


def _entities(sender: str, subject: str, body: str) -> Entities:
    text = f"{subject}\n{body}"
    firms = [f.strip() for f in _FIRMA.findall(text) if "Marmara" not in f]
    low = _norm(text)
    products = [p for p in _URUNLER if p in low]
    # "sızma zeytinyağı" bulunduysa "zeytinyağı" ayrıca listelenmez
    products = [p for p in products if not any(p != q and p in q for q in products)]
    return Entities(
        firma=list(dict.fromkeys(firms)),
        urun=products,
        miktar=list(dict.fromkeys(m.strip() for m in _MIKTAR.findall(text))),
        tarih=list(dict.fromkeys(_TARIH.findall(text))),
        siparis_no=list(dict.fromkeys(_SIPARIS.findall(text))),
    )


_OZET = {
    "tr": {
        "teklif_talebi": "fiyat teklifi veya fiyat bilgisi talep ediyor",
        "siparis": "sipariş veriyor veya mevcut bir siparişi onaylıyor",
        "sevkiyat_gumruk": "sevkiyat veya gümrük işlemleri hakkında yazıyor",
        "odeme_finans": "ödeme veya fatura konusunda yazıyor",
        "sikayet": "şikayette bulunuyor",
        "bilgi": "bilgi talep ediyor veya bir görüşme öneriyor",
        "bildirim": "otomatik bir hizmet bildirimi gönderdi",
        "spam": "istenmeyen ve alakasız bir mesaj gönderdi",
    },
    "en": {
        "teklif_talebi": "asks for a quotation or price information",
        "siparis": "places or confirms an order",
        "sevkiyat_gumruk": "writes about a shipment or customs clearance",
        "odeme_finans": "writes about a payment or an invoice",
        "sikayet": "files a complaint",
        "bilgi": "asks for information or proposes a meeting",
        "bildirim": "sent an automated service notification",
        "spam": "sent an unsolicited, irrelevant message",
    },
}
_AKSIYON = {
    "teklif_talebi": "Fiyat ve teslim koşullarını teyit edip teklifi hazırla.",
    "siparis": "Stok ve teslim tarihini kontrol edip siparişi onayla.",
    "sevkiyat_gumruk": "Lojistik/gümrük ekibine ilet ve güncel durumu teyit et.",
    "odeme_finans": "Finans ekibine ilet; vade ve ödeme kaydını kontrol et.",
    "sikayet": "Müşteri ilişkileri sorumlusuna ilet ve çözüm planı hazırla.",
    "bilgi": "İstenen bilgi veya belgeyi hazırlayıp yanıtla.",
    "bildirim": "İlgili hesabı veya hizmeti kontrol et; yanıt gerekmez.",
    "spam": "Spam olarak işaretle ve arşivle.",
}
_IMZA = "Marmara Gıda İthalat A.Ş. — Satış Operasyon"
_TASLAK = {
    "tr": {
        "teklif_talebi": "Fiyat teklifi talebiniz için teşekkür ederiz. Teklifimiz: [ONAY GEREKLİ: fiyat]. "
        "Tahmini teslim tarihi: [ONAY GEREKLİ: tarih]. Ek bilgi için bizimle iletişime geçebilirsiniz.",
        "siparis": "Siparişiniz için teşekkür ederiz. Siparişiniz tarafımıza ulaşmıştır; satış ekibimiz kontrol "
        "ettikten sonra onay bilgisi iletilecektir. Stok durumu: [ONAY GEREKLİ: stok]. "
        "Teslim tarihi: [ONAY GEREKLİ: tarih].",
        "sevkiyat_gumruk": "Bilgilendirmeniz için teşekkür ederiz. Konu lojistik ve gümrük ekibimiz tarafından "
        "incelenecektir. Güncel durum: [ONAY GEREKLİ: sevkiyat durumu].",
        "odeme_finans": "Mesajınız için teşekkür ederiz. Konu finans ekibimiz tarafından incelenecektir. "
        "Ödeme tarihi: [ONAY GEREKLİ: tarih].",
        "sikayet": "Yaşadığınız olumsuz deneyim için özür dileriz. Konuyu ilgili ekibimizle inceleyip "
        "en kısa sürede size dönüş yapacağız. Çözüm adımı: [ONAY GEREKLİ: çözüm].",
        "bilgi": "İlginiz için teşekkür ederiz. Talebinizi ilgili ekibimize ilettik; istediğiniz bilgi ve "
        "belgelerle size dönüş yapılacaktır.",
        "belirsiz": "Mesajınız için teşekkür ederiz. Talebinizi doğru yönlendirebilmemiz için konuyu "
        "biraz daha ayrıntılandırabilir misiniz?",
    },
    "en": {
        "teklif_talebi": "Thank you for your request for quotation. Our offer: [ONAY GEREKLİ: fiyat]. "
        "Estimated delivery date: [ONAY GEREKLİ: tarih]. Please contact us if you need further information.",
        "siparis": "Thank you for your order. It has reached us and our sales team will check it before "
        "sending a confirmation. Stock status: [ONAY GEREKLİ: stok]. Delivery date: [ONAY GEREKLİ: tarih].",
        "sevkiyat_gumruk": "Thank you for the update. Our logistics and customs team will review the matter. "
        "Current status: [ONAY GEREKLİ: sevkiyat durumu].",
        "odeme_finans": "Thank you for your message. Our finance team will review the matter. "
        "Payment date: [ONAY GEREKLİ: tarih].",
        "sikayet": "We are sorry for the inconvenience. We will review the matter with the relevant team and "
        "get back to you shortly. Next step: [ONAY GEREKLİ: çözüm].",
        "bilgi": "Thank you for your interest. We have forwarded your request to the relevant team, who will "
        "get back to you with the requested information and documents.",
        "belirsiz": "Thank you for your message. Could you please give us a few more details so that we can "
        "route your request correctly?",
    },
}


def _style_notes(user: str) -> dict[str, str]:
    """Üslup profili bloğundan hitap/kapanış/imza (gerçek model bunu kendisi yorumlar; mock basitçe uygular)."""
    if STYLE_MARKER not in user:
        return {}
    block = user.split(STYLE_MARKER, 1)[1].split(EMAIL_MARKER, 1)[0]
    out: dict[str, str] = {}
    for key, label in (("hitap", "Bu alıcıya önceki hitap"), ("hitap", "Hitap"), ("hitap", "Genel hitap kalıbı"), ("hitap", "Genel hitap"),
                       ("kapanis", "Kapanış"), ("imza", "İmza")):  # fmt: skip
        m = re.search(rf"^{label}[^:]*: «([^»]*)»", block, re.MULTILINE)
        if m and key not in out:
            out[key] = m.group(1)
    return out


def _signature_from(system: str) -> str:
    """Sistem isteminde ``"…" imzasıyla bitir`` biçiminde verilen imza (yoksa örnek şirket imzası)."""
    m = re.search(r'"([^"\n]+)" imzasıyla bitir', system)
    return m.group(1).replace(" / ", chr(10)) if m else _IMZA


def mock_analyze(system: str, user: str) -> LLMAnalysis:
    sender, subject, attachments, body = _parse(user)
    scores = _scores(subject, body)
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    (top_cat, top), (second_cat, second) = ranked[0], ranked[1]
    if top == 0:
        top_cat, confidence = "bilgi", 0.30  # hiçbir ipucu yok: tahmin, düşük güven
    else:
        margin = top - second
        confidence = min(0.95, 0.45 + 0.10 * top + 0.08 * margin)
        if margin == 0:
            confidence = min(confidence, 0.50)
    secondary = second_cat if top >= 2 and second >= 2 and second >= 0.6 * top else None

    lang = _language(f"{subject}\n{body}")
    full = _norm(f"{subject}\n{body}")
    urgent = any(re.search(p, full) for p in _URGENT) or (
        top_cat == "sikayet" and (body.count("!") >= 2 or len(re.findall(r"\b[A-ZÇĞİÖŞÜ]{4,}\b", body)) >= 2)
    )
    if top_cat in NO_REPLY or any(re.search(p, full) for p in _LOW_PRIORITY):
        priority = "düşük"
    elif urgent:
        priority = "acil"
    elif top_cat == "bilgi" and confidence >= 0.70:
        priority = "düşük"
    else:
        priority = "normal"

    ambiguous = confidence < 0.70
    draft = "" if top_cat in NO_REPLY else _TASLAK[lang]["belirsiz" if ambiguous else top_cat]
    name = sender if sender and sender != "Bilinmiyor" else ""
    st = _style_notes(user)
    signature = _signature_from(system)
    if draft and st:
        greet = st.get("hitap")
        if greet and "{" in greet:
            first = name.split()[0] if name else ""
            greet = greet.replace("{ad}", first).replace("{soyad}", name.split()[-1] if name else "")
            greet = re.sub(r"\s+([,.:!])", r"\1", re.sub(r"\s{2,}", " ", greet)).strip() if first else None
        draft = f"{greet or ('Merhaba,' if lang == 'tr' else 'Hello,')}\n\n{draft}"
        if st.get("kapanis"):
            draft += f"\n\n{st['kapanis']},"
        draft += f"\n{(st.get('imza') or signature).replace(' / ', chr(10))}"
    elif draft:
        if lang == "tr":
            draft = f"{f'Sayın {name},' if name else 'Merhaba,'}\n\n{draft}\n\nSaygılarımızla,\n{signature}"
        else:
            draft = f"{f'Dear {name},' if name else 'Hello,'}\n\n{draft}\n\nKind regards,\n{signature}"

    desc = _OZET["tr"][top_cat]  # özet her zaman Türkçe (iç ekip için)
    who = name or "Gönderen"
    first = _first_sentence(body)
    if first:
        head = "İ" if first[0] == "i" else first[0].upper()  # Türkçe büyük harf kuralı
        first = head + first[1:]
    if first and first[-1] not in ".!?":
        first += "."
    summary = f"{who} {desc}. {first or 'Mesajda başka ayrıntı yok.'}"  # her zaman 2 cümle
    action = "Gönderenden konuyu netleştirmesini iste." if ambiguous else _AKSIYON[top_cat]
    return LLMAnalysis(
        category=top_cat,
        confidence=round(confidence, 3),
        secondary_category=secondary,
        priority=priority,
        summary=summary,
        entities=_entities(sender, subject, body),
        suggested_action=action,
        draft_reply=draft,
        language=lang,
    )


assert set(_KW) == set(CATEGORIES)
register_mock(LLMAnalysis, mock_analyze)
