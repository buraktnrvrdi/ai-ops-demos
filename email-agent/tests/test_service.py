from email import message_from_bytes
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from emailagent.app import create_app
from emailagent.settings import EmailSettings
from shared.llm import get_llm

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
TODAY = "2026-11-27"


@pytest.fixture
def settings(tmp_path):
    return EmailSettings(
        api_token=TOKEN, database_url=f"sqlite:///{tmp_path / 'e.db'}", draft_dir=tmp_path / "taslak"
    )


@pytest.fixture
def client(settings):
    return TestClient(create_app(llm=get_llm("mock"), settings=settings))


def mail(n=1, **kw):
    data = {
        "message_id": f"m{n}@sample.example",
        "mailpit_id": f"mp{n}",
        "subject": "Fiyat teklifi talebi",
        "body": "Merhaba, 200 koli makarna için fiyat teklifi rica ederiz.\n\nAli Veli\nAtlas Trading GmbH",
        "sender": "Ali Veli <ali@atlas.example>",
        "received_at": f"{TODAY}T10:15:00+03:00",
        "attachments": [],
    }
    data.update(kw)
    return data


def test_process_stores_record_and_writes_draft_file_without_sending(client):
    r = client.post("/emails/process", headers=AUTH, json=mail())
    assert r.status_code == 200
    body = r.json()
    assert not body["duplicate"] and body["analysis"]["category"] == "teklif_talebi"
    eml = Path(body["draft_path"])
    msg = message_from_bytes(eml.read_bytes())
    assert msg["To"] == "Ali Veli <ali@atlas.example>" and msg["Subject"].startswith("Re: ")
    assert msg["In-Reply-To"] == "m1@sample.example" and msg["X-Taslak"].startswith("evet")


def test_same_message_is_processed_only_once(client):
    first = client.post("/emails/process", headers=AUTH, json=mail()).json()
    again = client.post("/emails/process", headers=AUTH, json=mail()).json()
    assert again["duplicate"] and again["analysis"] is None
    assert again["email_id"] == first["email_id"] and again["draft_id"] == first["draft_id"]


def test_spam_is_logged_without_draft(client):
    spam = mail(2, subject="Congratulations! You won the lottery prize",
                body="Congratulations, you have won! Click here and enter your card details.")  # fmt: skip
    body = client.post("/emails/process", headers=AUTH, json=spam).json()
    assert body["analysis"]["category"] == "spam" and body["draft_id"] is None


def test_pdf_attachment_is_reported_and_can_be_linked(client):
    body = client.post("/emails/process", headers=AUTH, json=mail(3, attachments=["fatura.pdf"])).json()
    assert body["has_pdf_attachments"]
    r = client.post(
        f"/emails/{body['email_id']}/attachments", headers=AUTH,
        json={"filename": "fatura.pdf", "document_id": 7, "document_status": "pending_review", "needs_review": True},
    )  # fmt: skip
    assert r.status_code == 201 and r.json()["document_id"] == 7
    assert client.post("/emails/999/attachments", headers=AUTH, json={"filename": "x.pdf"}).status_code == 404


def test_digest_summarises_the_day(client):
    client.post("/emails/process", headers=AUTH, json=mail(1))
    angry = mail(
        4,
        subject="BU NE REZALET!!!",
        body="3 HAFTADIR siparişimiz gelmedi!!! Bu kabul edilemez, ÇOK KIZGINIZ!!!",
    )
    client.post("/emails/process", headers=AUTH, json=angry)
    client.post("/emails/process", headers=AUTH, json=mail(5, received_at="2026-11-26T09:00:00+03:00"))
    client.post(
        "/errors", headers=AUTH, json={"workflow": "01", "node": "Analiz et", "message": "zaman aşımı"}
    )
    d = client.get(f"/digest?tarih={TODAY}", headers=AUTH).json()
    assert d["toplam"] == 2  # bir önceki günün e-postası sayılmaz
    assert [e["konu"] for e in d["acil"]] == ["BU NE REZALET!!!"]
    assert len(d["yanit_bekleyen"]) == 2
    assert any(k["kategori"] == "Şikayet" and k["adet"] == 1 for k in d["kategori_dagilimi"])
    assert "Günlük E-posta Özeti" in d["html"] and "BU NE REZALET!!!" in d["html"]


def test_digest_html_escapes_content(client):
    client.post("/emails/process", headers=AUTH, json=mail(6, subject="<script>alert(1)</script> teklif"))
    html = client.get(f"/digest.html?tarih={TODAY}", headers=AUTH).text
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_digest_rejects_bad_date(client):
    assert client.get("/digest?tarih=27.11.2026", headers=AUTH).status_code == 422


def test_email_bodies_are_not_stored(client, settings):
    from sqlalchemy import create_engine, text

    client.post(
        "/emails/process",
        headers=AUTH,
        json=mail(
            7, body="Merhaba, 200 koli makarna için fiyat teklifi rica ederiz. Gizli ikinci cümle burada."
        ),
    )
    with create_engine(settings.database_url).connect() as conn:
        rows = conn.execute(text("select * from email_log")).mappings().all()
    assert rows and all("Gizli ikinci cümle" not in str(dict(r)) for r in rows)


def test_new_endpoints_require_token(client):
    assert client.post("/emails/process", json=mail()).status_code == 401
    assert client.get("/digest").status_code == 401
    assert client.post("/errors", json={"workflow": "x", "message": "y"}).status_code == 401


def test_utc_and_istanbul_midnight_boundary(client):
    # 26 Kasım 22:30 UTC = 27 Kasım 01:30 İstanbul -> 27 Kasım raporunda görünmeli
    client.post("/emails/process", headers=AUTH, json=mail(8, received_at="2026-11-26T22:30:00Z"))
    assert client.get(f"/digest?tarih={TODAY}", headers=AUTH).json()["toplam"] == 1
    assert client.get("/digest?tarih=2026-11-26", headers=AUTH).json()["toplam"] == 0
    assert client.get(f"/emails?tarih={TODAY}", headers=AUTH).json()[0]["saat"] == "01:30"


def test_email_list_without_date_returns_newest_first_with_filters(client):
    client.post("/emails/process", headers=AUTH, json=mail(1, received_at="2026-11-27T09:00:00+03:00"))
    client.post("/emails/process", headers=AUTH, json=mail(2, received_at="2026-11-28T09:00:00+03:00",
                subject="BU NE REZALET!!!", body="3 HAFTADIR gelmedi!!! Kabul edilemez, ÇOK KIZGINIZ!!!"))  # fmt: skip
    rows = client.get("/emails", headers=AUTH).json()
    assert [r["id"] for r in rows] == [2, 1]
    assert [r["id"] for r in client.get("/emails?oncelik=acil", headers=AUTH).json()] == [2]
    assert [r["id"] for r in client.get("/emails?insan=true", headers=AUTH).json()] == [2]
    assert rows[0]["tarih"] == "2026-11-28 09:00" and rows[0]["taslak_durumu"] == "taslak"


def test_email_detail_contains_draft_and_entities(client):
    eid = client.post("/emails/process", headers=AUTH, json=mail(3)).json()["email_id"]
    d = client.get(f"/emails/{eid}", headers=AUTH).json()
    assert d["gonderen_adres"] == "ali@atlas.example" and d["varliklar"]["urun"] == ["makarna"]
    assert d["taslak"]["durum"] == "taslak" and d["taslak"]["yer_tutucular"]
    assert client.get("/emails/999", headers=AUTH).status_code == 404


def test_human_can_edit_and_approve_draft_without_sending(client):
    eid = client.post("/emails/process", headers=AUTH, json=mail(4)).json()["email_id"]
    d = client.patch(
        f"/emails/{eid}/draft", headers=AUTH, json={"body": "Sayın Ali,\n\nFiyat 12,50 EUR.\n"}
    ).json()
    assert d["taslak"]["metin"].startswith("Sayın Ali") and d["taslak"]["yer_tutucular"] == []
    eml = Path(client.post("/emails/process", headers=AUTH, json=mail(4)).json()["draft_path"]).read_text()
    assert "12,50 EUR" in eml  # .eml dosyası insan düzeltmesiyle yeniden yazıldı
    d = client.post(f"/emails/{eid}/draft/status", headers=AUTH, json={"status": "onaylandi"}).json()
    assert d["taslak"]["durum"] == "onaylandi"
    assert (
        client.post(f"/emails/{eid}/draft/status", headers=AUTH, json={"status": "gonderildi"}).status_code
        == 422
    )
    assert client.get("/stats", headers=AUTH).json()["onaylanan_taslak"] == 1


def test_spam_has_no_draft_to_edit(client):
    spam = mail(5, subject="Congratulations! You won the lottery prize",
                body="Congratulations, you have won! Click here and enter your card details.")  # fmt: skip
    eid = client.post("/emails/process", headers=AUTH, json=spam).json()["email_id"]
    assert client.patch(f"/emails/{eid}/draft", headers=AUTH, json={"body": "x"}).status_code == 409


def test_stats(client):
    client.post("/emails/process", headers=AUTH, json=mail(6))
    s = client.get("/stats", headers=AUTH).json()
    assert s["toplam"] == 1 and s["taslak_bekleyen"] == 1 and s["son_islenen"]


# -- kaynaklar (RAG) kaydedilir ve panele döner ---------------------------------------------------------
class CitingLLM:
    """Bilgi tabanından gelen ilk parçaya atıf yapan sahte model."""

    name = "citing"

    def complete(self, *, system, user, schema, images=None):
        from emailagent.schemas import Entities, LLMAnalysis

        return LLMAnalysis(
            category="sikayet", confidence=0.9, secondary_category=None, priority="normal",
            summary="Bir. İki.", suggested_action="İncele.", language="tr",
            draft_reply="Merhaba, hasar bildirimi 7 gün içinde yapılmalıdır.",
            entities=Entities(firma=[], urun=[], miktar=[], tarih=[], siparis_no=[]),
            sources_used=["iade-ve-hasar#1"],
        )  # fmt: skip


def test_sources_are_stored_and_returned_in_detail_and_list(settings):
    client = TestClient(create_app(llm=CitingLLM(), settings=settings))
    body = "Dün gelen konteynerde 4 koli ezilmiş çıktı. Hasarlı kolilerin bildirimi için kaç günümüz var?"
    r = client.post("/emails/process", json=mail(1, subject="Hasarlı koliler", body=body), headers=AUTH)
    assert r.status_code == 200
    assert [s["id"] for s in r.json()["analysis"]["sources"]] == ["iade-ve-hasar#1"]
    eid = r.json()["email_id"]

    detail = client.get(f"/emails/{eid}", headers=AUTH).json()
    assert [k["id"] for k in detail["kaynaklar"]] == ["iade-ve-hasar#1"]
    assert "Hasar" in detail["kaynaklar"][0]["baslik"] and "7 gün" in detail["kaynaklar"][0]["metin"]
    assert detail["kaynak_sayisi"] == 1
    assert client.get("/emails", headers=AUTH).json()[0]["kaynak_sayisi"] == 1


def test_email_without_sources_has_empty_list(client):
    eid = client.post("/emails/process", json=mail(1), headers=AUTH).json()["email_id"]
    detail = client.get(f"/emails/{eid}", headers=AUTH).json()
    assert detail["kaynaklar"] == [] and detail["kaynak_sayisi"] == 0


def test_existing_database_without_sources_column_is_migrated(tmp_path):
    from sqlalchemy import text

    from emailagent.db import EmailLog, make_session_factory
    from emailagent.service import email_detail

    url = f"sqlite:///{tmp_path / 'old.db'}"
    engine, factory = make_session_factory(url)
    with factory() as session:
        from datetime import UTC, datetime

        session.add(
            EmailLog(
                message_id="old@x", received_at=datetime.now(UTC), sender_name="A", subject="S", category="bilgi",
                confidence=0.9, priority="normal", language="tr", summary="s", suggested_action="a",
                needs_human=False, needs_human_reasons="", entities_json="{}", pii_masked_json="{}",
                has_attachments=False, provider="mock",
            )
        )  # fmt: skip
        session.commit()
    with engine.begin() as conn:  # eski şemayı taklit et: sütun yok
        conn.execute(text("ALTER TABLE email_log DROP COLUMN sources_json"))
    engine.dispose()

    _engine, factory2 = make_session_factory(url)  # açılışta sütun eklenir, eski kayıt korunur
    with factory2() as session:
        old = session.query(EmailLog).one()
        assert old.sources_json == "[]"
        assert email_detail(old)["kaynaklar"] == []
