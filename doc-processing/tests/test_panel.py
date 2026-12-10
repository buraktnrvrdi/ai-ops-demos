"""Tek panel: genel bakış, e-postalar, taslak düzenleme, günlük özet, sistem sayfası."""

from urllib.parse import unquote_plus

import pytest
from fastapi.testclient import TestClient

from docproc.app import create_app
from docproc.integrations import ServiceUnavailable, send_sample_emails
from docproc.settings import Settings
from shared.llm import get_llm

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def email(i=1, **kw):
    e = {
        "id": i, "gonderen": "Ali Veli", "konu": f"Konu {i}", "kategori": "Şikayet", "kategori_kodu": "sikayet",
        "oncelik": "acil", "ozet": "Ali Veli şikayette bulunuyor. Paletler hasarlı.", "aksiyon": "Çözüm planı hazırla.",
        "insan": True, "nedenler": ["kızgın müşteri"], "taslak_yer_tutucular": ["çözüm"], "taslak_durumu": "taslak",
        "ek_sayisi": 1, "guven": 0.9, "saat": "10:15", "tarih": "2026-11-29 10:15",
    }  # fmt: skip
    e.update(kw)
    return e


class FakeEmailClient:
    def __init__(self):
        self.calls = []
        self.draft = "Sayın Ali Veli,\n\nÇözüm adımı: [ONAY GEREKLİ: çözüm].\n\nSaygılarımızla"
        self.status = "taslak"
        self.usage = {"model": "gemini-x", "giris_token": 1234, "cikis_token": 210, "sure": 1.25, "cagri": 1,
                      "olculdu": True, "maliyet_usd": None}  # fmt: skip
        self.llm_stats = {"olculen_eposta": 3, "giris_token_toplam": 3000, "cikis_token_toplam": 600,
                          "token_ortalama": 1200, "sure_ortalama": 1.4, "maliyet_toplam_usd": None,
                          "maliyet_ortalama_usd": None}  # fmt: skip
        self.sources = [
            {"id": "iade-ve-hasar#1", "baslik": "İade, Hasar ve Şikayet Politikası — Hasarlı ürün bildirimi",
             "metin": "Hasarlar teslim tarihinden itibaren 7 gün içinde bildirilmelidir. <b>x</b>"},
        ]  # fmt: skip

    def health(self):
        return {"status": "ok", "llm_provider": "mock"}

    def stats(self):
        return {"toplam": 3, "bugun": 3, "acil": 1, "insan_gereken": 1, "taslak_bekleyen": 2,
                "onaylanan_taslak": 0, "spam": 1, "son_islenen": "2026-11-29 10:16:00", "llm": self.llm_stats}  # fmt: skip

    def emails(self, **flt):
        self.calls.append(("emails", flt))
        return [email(1), email(2, oncelik="normal", insan=False, konu="<b>kalın</b>", ek_sayisi=0)]

    def email(self, email_id):
        return email(email_id) | {
            "gonderen_adres": "ali@x.example", "ikincil_kategori": "Ödeme / Finans", "dil": "tr",
            "varliklar": {"firma": ["Atlas GmbH"], "urun": [], "miktar": ["200 koli"], "tarih": [], "siparis_no": ["PO-1"]},
            "maskelenen": {"IBAN": 1}, "saglayici": "mock", "kaynaklar": self.sources, "kullanim": self.usage,
            "taslak": {"id": 1, "metin": self.draft, "yer_tutucular": ["çözüm"], "durum": self.status,
                       "durum_etiketi": "Taslak"},
            "ekler": [{"dosya": "fatura.pdf", "belge_id": 7, "durum": "pending_review", "inceleme": True}],
        }  # fmt: skip

    def update_draft(self, email_id, body):
        self.calls.append(("update", email_id, body))
        self.draft = body

    def set_draft_status(self, email_id, status):
        self.calls.append(("status", email_id, status))
        self.status = status

    def digest(self, tarih=None):
        return {
            "tarih": tarih,
            "html": "<html><body><h1>Günlük E-posta Özeti</h1><script>x()</script></body></html>",
        }


class DownEmailClient:
    def __getattr__(self, name):
        def fail(*a, **k):
            raise ServiceUnavailable("Servise ulaşılamadı")

        return fail


@pytest.fixture
def make_client(tmp_path):
    def make(email_client):
        settings = Settings(f"sqlite:///{tmp_path / 'p.db'}", tmp_path / "up", TOKEN)
        c = TestClient(create_app(settings, llm=get_llm("mock"), email_client=email_client))
        c.post("/login", data={"token": TOKEN})
        return c

    return make


@pytest.fixture
def fake():
    return FakeEmailClient()


@pytest.fixture
def client(make_client, fake):
    return make_client(fake)


def test_all_pages_require_login(make_client, fake, tmp_path):
    settings = Settings(f"sqlite:///{tmp_path / 'q.db'}", tmp_path / "up", TOKEN)
    anon = TestClient(create_app(settings, llm=get_llm("mock"), email_client=fake))
    for path in ("/", "/belgeler", "/eposta", "/eposta/1", "/ozet", "/sistem"):
        r = anon.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login", path


def test_single_navigation_on_every_page(client):
    for path in ("/", "/belgeler", "/eposta", "/eposta/1", "/ozet", "/sistem"):
        html = client.get(path).text
        for label in ("Genel bakış", "Belgeler", "E-postalar", "Günlük özet", "Ayarlar"):
            assert label in html, (path, label)


def test_overview_shows_documents_and_emails(client):
    html = client.get("/").text
    assert "İnceleme bekliyor" in html and "Acil" in html and "Konu 1" in html
    assert 'action="/demo/fatura"' not in html  # demo düğmesi yalnızca demo kipinde


def test_overview_survives_email_service_outage(make_client):
    r = make_client(DownEmailClient()).get("/")
    assert r.status_code == 200 and "E-posta servisine ulaşılamadı" in r.text


def test_email_list_filters_and_escapes(client, fake):
    html = client.get("/eposta?insan=1&kategori=sikayet").text
    assert ("emails", {"kategori": "sikayet", "oncelik": None, "insan": "true"}) in fake.calls
    assert "Konu 1" in html and "İnsan gerekli" in html and "📎" in html
    assert "<b>kalın</b>" not in html and "&lt;b&gt;kalın&lt;/b&gt;" in html


def test_email_detail_shows_analysis_draft_and_document_link(client):
    html = client.get("/eposta/5").text
    assert "Yapay zekâ analizi" in html and "Çözüm planı hazırla." in html
    assert "İnsan kontrolü gerekli" in html and "kızgın müşteri" in html
    assert "[ONAY GEREKLİ: çözüm]" in html and "Metni kopyala" in html
    assert 'href="/ui/documents/7"' in html and "IBAN (1)" in html
    assert "Sistem bu yanıtı göndermez" in html


def test_saving_draft_goes_through_email_service(client, fake):
    r = client.post("/eposta/5/taslak", data={"metin": "Yeni metin"}, follow_redirects=False)
    assert r.status_code == 303 and "Taslak kaydedildi" in unquote_plus(r.headers["location"])
    assert ("update", 5, "Yeni metin") in fake.calls


def test_approving_saves_latest_text_then_sets_status(client, fake):
    r = client.post(
        "/eposta/5/durum", data={"durum": "onaylandi", "metin": "Son metin"}, follow_redirects=False
    )
    assert r.status_code == 303
    assert fake.calls[-2:] == [("update", 5, "Son metin"), ("status", 5, "onaylandi")]


def test_invalid_draft_status_is_rejected(client, fake):
    client.post("/eposta/5/durum", data={"durum": "gonder"}, follow_redirects=False)
    assert not any(c[0] == "status" for c in fake.calls)


def test_digest_is_sandboxed(client):
    html = client.get("/ozet?tarih=2026-11-29").text
    assert "<iframe" in html and "sandbox" in html and 'value="2026-11-29"' in html
    assert "<script>x()</script>" not in html  # rapor HTML'i srcdoc içinde kaçışlı


def test_system_page_reports_services_without_any_test_tools(client):
    html = client.get("/sistem").text
    assert "E-posta analiz servisi — çalışıyor" in html and "Gelen kutusu (IMAP) — ayarlı değil" in html
    for leftover in ("Mailpit", "n8n", "Örnek e-postaları yükle", "Tek faturalık demo", "demo"):
        assert leftover not in html, leftover


def test_sample_data_routes_exist_only_in_demo_mode(client):
    for path in ("/sistem/ornek-epostalar", "/demo/fatura"):
        assert client.post(path, follow_redirects=False).status_code == 404


def test_seed_refuses_non_local_smtp(tmp_path):
    s = Settings("sqlite://", tmp_path, TOKEN, mailpit_smtp_host="smtp.gmail.com")
    with pytest.raises(ServiceUnavailable, match="yerel"):
        send_sample_emails(s)


def test_document_from_email_links_back(client, corpus, fake, monkeypatch):
    out, docs = corpus
    invoice = next(doc for doc in docs if doc.doc_type == "commercial_invoice")
    pdf = (out / "documents" / f"{invoice.stem}.pdf").read_bytes()
    r = client.post(
        "/webhooks/document", headers=AUTH, data={"source_ref": "email:12"},
        files={"file": ("ek.pdf", pdf, "application/pdf")},
    )  # fmt: skip
    assert r.status_code == 201
    document_id = r.json()["id"]
    detail = fake.email(12)
    detail["ekler"][0]["belge_id"] = document_id
    monkeypatch.setattr(fake, "email", lambda email_id: detail)

    html = client.get("/eposta/12").text
    assert f'href="/ui/documents/{document_id}"' in html and "Ekli faturayı aç" in html
    html = client.get(f"/ui/documents/{document_id}").text
    assert 'href="/eposta/12"' in html and "Kaynak e-postayı aç" in html


def test_email_detail_shows_sources_with_text_and_escapes(client):
    html = client.get("/eposta/5").text
    assert "Taslağın dayandığı kaynaklar" in html
    assert "iade-ve-hasar#1" in html and "Hasarlı ürün bildirimi" in html
    assert "7 gün içinde bildirilmelidir" in html
    assert "<b>x</b>" not in html and "&lt;b&gt;x&lt;/b&gt;" in html  # kaynak metni kaçırılır


def test_email_detail_without_sources_says_so(client, fake):
    fake.sources = []
    html = client.get("/eposta/5").text
    assert "bilgi tabanından kaynak kullanılmadı" in html and "iade-ve-hasar#1" not in html


def test_email_list_shows_source_badge(client, fake):
    original = fake.emails
    fake.emails = lambda **flt: [email(1, kaynak_sayisi=2), email(2, kaynak_sayisi=0, konu="Diğer")]
    html = client.get("/eposta").text
    fake.emails = original
    assert "📚2" in html and html.count("📚") == 1


def test_email_detail_shows_llm_usage_without_inventing_cost(client):
    html = client.get("/eposta/5").text
    assert "LLM kullanımı" in html and "gemini-x" in html
    assert "<b>1234</b>" in html and "<b>210</b>" in html and "1.25 sn" in html
    assert "model fiyatı ayarlanmadı" in html and "$" not in html.split("LLM kullanımı")[1].split("</dl>")[0]


def test_email_detail_shows_cost_when_available(client, fake):
    fake.usage = fake.usage | {"maliyet_usd": 0.00123}
    assert "$0.00123" in client.get("/eposta/5").text


def test_email_detail_marks_unmeasured_tokens(client, fake):
    fake.usage = fake.usage | {"olculdu": False, "giris_token": 0, "cikis_token": 0}
    assert "token bildirmiyor" in client.get("/eposta/5").text


def test_system_page_summarises_usage(client, fake):
    html = client.get("/sistem").text
    assert "LLM kullanımı ve maliyet" in html and "1200" in html and "3000 / 600" in html and "1.4 sn" in html
    assert "fiyatı ayarlanmadı" in html
    fake.llm_stats = fake.llm_stats | {"maliyet_toplam_usd": 0.0123, "maliyet_ortalama_usd": 0.0041}
    html2 = client.get("/sistem").text
    assert "$0.0123" in html2 and "$0.00410" in html2


def test_system_page_without_measured_tokens_explains(client, fake):
    fake.llm_stats = {"olculen_eposta": 0, "sure_ortalama": 0.4}
    html = client.get("/sistem").text
    assert "Henüz token ölçümü yok" in html and "0.4 sn" in html


def test_settings_hub_groups_rarely_used_pages_and_sidebar_stays_short(client):
    home = client.get("/").text
    assert "/ayarlar" in home
    for hidden in ("/dogruluk", "/ogrenilen", "/geri-bildirim", "/entegrasyonlar", "/uslup"):
        assert f'href="{hidden}"' not in home  # günlük menüde değil, Ayarlar'da
    hub = client.get("/ayarlar").text
    for link in ("/dogruluk", "/ogrenilen", "/geri-bildirim", "/entegrasyonlar", "/sistem", "/uslup"):
        assert f'href="{link}"' in hub
    assert "Kalite" in hub and "Bağlantılar ve sistem" in hub
    assert "← Ayarlar" in client.get("/dogruluk").text  # alt sayfada geri bağlantısı
    assert "← Ayarlar" not in hub


def test_docbee_brand_and_favicon_render_cleanly(tmp_path):
    import re

    from fastapi.testclient import TestClient

    from docproc.app import create_app
    from docproc.settings import Settings

    s = Settings(database_url=f"sqlite:///{tmp_path}/a.db", upload_dir=str(tmp_path / "u"), api_token="t")
    page = TestClient(create_app(s)).get("/login").text
    icon = re.search(r'<link rel="icon" type="image/svg\+xml" href="([^"]*)">', page)
    assert icon and icon.group(1).startswith("data:image/svg+xml,")  # tırnak içermez, HTML'i bozmaz
    assert "doc<span" in page and "Operasyon Paneli" not in page
