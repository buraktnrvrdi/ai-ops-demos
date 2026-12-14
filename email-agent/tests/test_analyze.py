import pytest
from fastapi.testclient import TestClient

from emailagent.analyze import NEEDS_HUMAN_THRESHOLD, analyze_email, sender_display_name
from emailagent.app import create_app
from emailagent.schemas import AnalyzeRequest, Entities, LLMAnalysis
from emailagent.settings import EmailSettings
from shared.llm import LLMError, get_llm

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeLLM:
    """İstenen sabit analizi döndürür ve gönderilen mesajı kaydeder."""

    name = "fake"

    def __init__(self, **overrides):
        base = dict(
            category="teklif_talebi", confidence=0.9, secondary_category=None, priority="normal",
            summary="Bir. İki.", suggested_action="Teklif hazırla.", language="tr",
            draft_reply="Merhaba,\n\nTeşekkürler. Fiyat: [ONAY GEREKLİ: fiyat].",
            entities=Entities(firma=[], urun=[], miktar=[], tarih=[], siparis_no=[]),
        )  # fmt: skip
        base.update(overrides)
        self.result = LLMAnalysis(**base)
        self.user = None

    def complete(self, *, system, user, schema, images=None):
        self.user = user
        return self.result


def req(**kw):
    data = dict(
        subject="Teklif",
        body="Merhaba, 100 koli makarna için fiyat rica ederiz.",
        sender="Ali Veli <ali@x.example>",
    )
    data.update(kw)
    return AnalyzeRequest(**data)


def test_pii_is_masked_before_reaching_the_llm():
    llm = FakeLLM()
    body = "IBAN: TR12 3456 7890 1234 5678 9012 34, tel +90 532 000 00 01, TC 10000000146, mail a@b.example"
    res = analyze_email(req(body=body), llm)
    for secret in ("TR12 3456", "532 000 00 01", "10000000146", "a@b.example"):
        assert secret not in llm.user
    assert res.pii_masked == {"IBAN": 1, "TELEFON": 1, "TCKN": 1, "E-POSTA": 1}


def test_sender_address_is_not_sent_only_display_name():
    llm = FakeLLM()
    analyze_email(req(sender="Ali Veli <ali.veli@firma.example>"), llm)
    assert "Gönderen: Ali Veli" in llm.user and "ali.veli@" not in llm.user
    assert sender_display_name(None) == "Bilinmiyor"


def test_confident_single_topic_mail_needs_no_human():
    res = analyze_email(req(), FakeLLM())
    assert not res.needs_human and res.draft_only and res.draft_placeholders == ["fiyat"]


def test_low_confidence_needs_human():
    res = analyze_email(req(), FakeLLM(confidence=NEEDS_HUMAN_THRESHOLD - 0.01))
    assert res.needs_human and "dusuk_guven" in res.needs_human_reasons


def test_two_topics_need_human():
    res = analyze_email(req(), FakeLLM(secondary_category="odeme_finans"))
    assert res.needs_human_reasons == ["iki_konu"]


def test_urgent_complaint_needs_human():
    res = analyze_email(req(), FakeLLM(category="sikayet", priority="acil"))
    assert "kizgin_musteri" in res.needs_human_reasons


def test_invented_price_in_draft_is_removed_and_flagged():
    llm = FakeLLM(draft_reply="Merhaba, birim fiyatımız 2,35 EUR ve teslim 3 gün içinde yapılır.")
    res = analyze_email(req(), llm)
    assert "2,35 EUR" not in res.draft_reply and "3 gün" not in res.draft_reply
    assert set(res.draft_placeholders) == {"fiyat", "teslim süresi"}
    assert "taslakta_dogrulanamayan_bilgi" in res.needs_human_reasons


def test_spam_never_gets_a_draft():
    res = analyze_email(req(), FakeLLM(category="spam", draft_reply="Thanks, click here!"))
    assert res.draft_reply == "" and res.draft_placeholders == []


def test_notifications_never_get_a_draft():
    res = analyze_email(req(), FakeLLM(category="bildirim", priority="düşük", draft_reply="Teşekkürler!"))
    assert res.category == "bildirim" and res.draft_reply == "" and not res.needs_human


def test_prompt_separates_notifications_from_spam():
    from emailagent.prompts import system_prompt

    text = system_prompt()
    assert "- bildirim:" in text and "spam DEĞİLDİR" in text and '"bildirim" kategorisine koy' in text


@pytest.mark.parametrize(
    "subject,body",
    [
        ("Application to Taskade successfully submitted", "Your application was sent. Good luck!"),
        ("deploy failed for ai-ops-demos", "Your service deploy failed at 08:14. View logs."),
        ("Security alert", "New sign-in to your Google Account from Mac."),
        ("Başvurunuz alındı", "İlgili ilana başvurunuz alındı. Bu e-posta otomatik olarak gönderilmiştir."),
    ],
)
def test_mock_classifies_service_notifications_as_notifications(subject, body):
    res = analyze_email(
        req(subject=subject, body=body, sender="Bildirim <noreply@hizmet.example>"), get_llm("mock")
    )
    assert res.category == "bildirim" and res.draft_reply == "" and res.priority == "düşük"


def test_mask_tokens_are_dropped_from_entities():
    ents = Entities(
        firma=["Atlas GmbH", "[E-POSTA]", "Atlas GmbH"], urun=[], miktar=[], tarih=[], siparis_no=[]
    )
    res = analyze_email(req(), FakeLLM(entities=ents))
    assert res.entities.firma == ["Atlas GmbH"]


def test_attachment_flag():
    assert analyze_email(req(attachments=["fatura.pdf"]), FakeLLM()).has_attachments


def test_mock_replies_in_sender_language_and_signs_as_company():
    en = analyze_email(
        req(subject="Request for quotation", body="Hello, please quote 10 pallets of pasta. Kind regards"),
        get_llm("mock"),
    )
    assert en.language == "en" and en.draft_reply.startswith("Dear Ali Veli,")
    assert "Marmara Gıda İthalat A.Ş." in en.draft_reply
    tr = analyze_email(req(), get_llm("mock"))
    assert tr.language == "tr" and tr.draft_reply.startswith("Sayın Ali Veli,")
    assert tr.summary.count(".") >= 2  # iki cümlelik özet


def test_mock_flags_vague_mail_for_human():
    res = analyze_email(req(subject="Rica", body="Gerekli işlemi yapabilirseniz seviniriz."), get_llm("mock"))
    assert res.needs_human and res.confidence < NEEDS_HUMAN_THRESHOLD
    assert "ayrıntılandırabilir" in res.draft_reply


def test_mock_extracts_entities():
    body = "Merhaba, PO-2026-5521 için 400 koli sızma zeytinyağı 15 Aralık 2026 teslim.\n\nElif\nAnadolu Market Zinciri A.Ş."
    ents = analyze_email(req(body=body), get_llm("mock")).entities
    assert ents.siparis_no == ["PO-2026-5521"] and ents.miktar == ["400 koli"]
    assert ents.urun == ["sızma zeytinyağı"] and ents.tarih == ["15 Aralık 2026"]
    assert ents.firma == ["Anadolu Market Zinciri A.Ş."]


def test_mock_classification_on_dataset_is_sane(email_set):
    """Gerileme koruması: mock sınıflandırıcı veri setinde en az %85 doğru olmalı."""
    emails, truth = email_set
    llm = get_llm("mock")
    correct = sum(
        analyze_email(AnalyzeRequest(subject=e["subject"], body=e["body"], sender=e["from"]), llm).category
        == truth[e["id"]]["category"]
        for e in emails
    )
    assert correct / len(emails) >= 0.85


# ---- HTTP servisi ------------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path):
    return EmailSettings(
        api_token=TOKEN, database_url=f"sqlite:///{tmp_path / 'e.db'}", draft_dir=tmp_path / "taslak"
    )


@pytest.fixture
def client(settings):
    return TestClient(create_app(llm=get_llm("mock"), settings=settings))


def test_service_requires_token(client):
    assert client.post("/analyze", json={"subject": "a", "body": "b"}).status_code == 401
    bad = {"Authorization": "Bearer yanlis"}
    assert client.post("/analyze", headers=bad, json={"subject": "a", "body": "b"}).status_code == 401


def test_service_refuses_to_start_without_token(monkeypatch):
    monkeypatch.delenv("API_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="API_TOKEN"):
        create_app(None, get_llm("mock"))


def test_analyze_endpoint_returns_full_schema(client):
    r = client.post(
        "/analyze",
        headers=AUTH,
        json={"subject": "Sipariş onayı", "body": "Merhaba, siparişimizi onaylıyoruz."},
    )
    assert r.status_code == 200
    body = r.json()
    for key in ("category", "confidence", "priority", "summary", "entities", "suggested_action",
                "draft_reply", "language", "needs_human"):  # fmt: skip
        assert key in body
    assert body["draft_only"] is True and body["provider"] == "mock"


def test_oversized_body_is_rejected(client):
    r = client.post("/analyze", headers=AUTH, json={"subject": "a", "body": "x" * 20_001})
    assert r.status_code == 422


def test_service_has_no_send_endpoint(client):
    paths = {route.path for route in client.app.routes}
    assert not any("send" in p or "gonder" in p for p in paths)
    assert client.get("/health").json()["sends_email"] is False


def test_llm_failure_returns_502_without_content(settings):
    class Broken:
        name = "broken"

        def complete(self, **kw):
            raise LLMError("OpenAI isteği başarısız: APIConnectionError")

    c = TestClient(create_app(llm=Broken(), settings=settings))
    r = c.post("/analyze", headers=AUTH, json={"subject": "gizli konu", "body": "gizli içerik"})
    assert r.status_code == 502 and "gizli" not in r.text
