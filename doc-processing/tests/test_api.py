import io

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from docproc.app import create_app
from docproc.settings import Settings
from shared.llm import get_llm

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def env(tmp_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        upload_dir=tmp_path / "uploads",
        api_token=TOKEN,
    )
    app = create_app(settings, llm=get_llm("mock"))
    return TestClient(app), settings


@pytest.fixture
def client(env):
    return env[0]


@pytest.fixture
def pdfs(corpus):
    out, docs = corpus
    by_idx = {d.idx: (d.stem, (out / "documents" / f"{d.stem}.pdf").read_bytes()) for d in docs}
    return by_idx  # idx -> (ad, bayt); 1 temiz PL, 5 yanlış toplam, 9 tarama, 11: 1'in mükerreri


def upload(client, pdf, name="x.pdf", url="/documents"):
    return client.post(url, headers=AUTH, files={"file": (name, pdf, "application/pdf")})


def test_health_is_open_but_documents_require_token(client):
    assert client.get("/health").json()["llm_provider"] == "mock"
    assert client.get("/documents").status_code == 401
    assert client.get("/documents", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/documents", headers=AUTH).status_code == 200


def test_app_refuses_to_start_without_token(tmp_path):
    with pytest.raises(RuntimeError, match="API_TOKEN"):
        create_app(Settings(f"sqlite:///{tmp_path / 'a.db'}", tmp_path, ""))


def test_clean_document_is_auto_approved(client, pdfs):
    r = upload(client, pdfs[1][1])
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "auto_approved" and body["needs_review"] is False
    assert body["extraction"]["document_type"]["value"] == "packing_list"


def test_wrong_total_goes_to_review_queue_with_reason(client, pdfs):
    body = upload(client, pdfs[5][1]).json()
    assert body["status"] == "pending_review"
    assert "subtotal_mismatch" in {i["code"] for i in body["issues"]}
    assert "subtotal" in body["review_fields"]


def test_scanned_document_uses_vision_path(client, pdfs):
    body = upload(client, pdfs[9][1]).json()
    assert body["source"] == "vision" and body["status"] == "pending_review"


def test_rejects_non_pdf_and_oversized_files(client, monkeypatch):
    assert upload(client, b"not a pdf").status_code == 415
    monkeypatch.setattr("docproc.app.MAX_UPLOAD_BYTES", 100)
    assert upload(client, b"%PDF-" + b"0" * 200).status_code == 413


def test_hostile_filename_is_sanitised_and_not_used_as_path(env, pdfs):
    client, settings = env
    body = upload(client, pdfs[1][1], name="../../etc/passwd.pdf").json()
    assert "/" not in body["filename"]
    stored = list(settings.upload_dir.glob("*.pdf"))
    assert len(stored) == 1 and stored[0].parent == settings.upload_dir


def test_list_filter_and_get_detail(client, pdfs):
    a = upload(client, pdfs[1][1]).json()["id"]
    b = upload(client, pdfs[5][1]).json()["id"]
    assert {d["id"] for d in client.get("/documents", headers=AUTH).json()} == {a, b}
    pending = client.get("/documents?status=pending_review", headers=AUTH).json()
    assert [d["id"] for d in pending] == [b]
    assert client.get(f"/documents/{b}", headers=AUTH).json()["filename"] == "x.pdf"
    assert client.get("/documents/999", headers=AUTH).status_code == 404


def test_pdf_preview_is_served(client, pdfs):
    doc_id = upload(client, pdfs[1][1]).json()["id"]
    r = client.get(f"/documents/{doc_id}/pdf", headers=AUTH)
    assert r.status_code == 200 and r.content.startswith(b"%PDF-")
    assert r.headers["x-content-type-options"] == "nosniff"


def test_correcting_fields_clears_issue_and_is_audited(client, pdfs):
    body = upload(client, pdfs[5][1]).json()
    doc_id = body["id"]
    true_subtotal = sum(i["total"]["value"] for i in body["extraction"]["items"])
    r = client.patch(
        f"/documents/{doc_id}/fields", headers={**AUTH, "X-Actor": "ayse"},
        json={"changes": {"subtotal": f"{true_subtotal:.2f}"}},
    )  # fmt: skip
    assert r.status_code == 200
    out = r.json()
    assert out["applied"][0]["field"] == "subtotal"
    assert "subtotal_mismatch" not in {i["code"] for i in out["issues"]}
    assert out["extraction"]["subtotal"]["confidence"] == 1.0
    audit = client.get(f"/documents/{doc_id}/audit", headers=AUTH).json()
    edit = next(a for a in audit if a["action"] == "field_edited")
    assert edit["actor"] == "ayse" and edit["field"] == "subtotal" and edit["old"] != edit["new"]


def test_patch_with_unchanged_value_writes_no_audit_row(client, pdfs):
    body = upload(client, pdfs[5][1]).json()
    same = body["extraction"]["document_number"]["value"]
    r = client.patch(
        f"/documents/{body['id']}/fields", headers=AUTH, json={"changes": {"document_number": same}}
    )
    assert r.json()["applied"] == []


def test_patch_rejects_unknown_field_and_bad_number(client, pdfs):
    doc_id = upload(client, pdfs[5][1]).json()["id"]
    url = f"/documents/{doc_id}/fields"
    assert client.patch(url, headers=AUTH, json={"changes": {"nope": "1"}}).status_code == 422
    assert client.patch(url, headers=AUTH, json={"changes": {"subtotal": "abc"}}).status_code == 422


def test_item_field_can_be_corrected(client, pdfs):
    doc_id = upload(client, pdfs[5][1]).json()["id"]
    r = client.patch(f"/documents/{doc_id}/fields", headers=AUTH, json={"changes": {"items[0].unit": "kg"}})
    assert r.json()["extraction"]["items"][0]["unit"]["value"] == "kg"


def test_approve_flow_and_state_guards(client, pdfs):
    doc_id = upload(client, pdfs[5][1]).json()["id"]
    assert client.post(f"/documents/{doc_id}/approve", headers=AUTH).json()["status"] == "approved"
    assert client.post(f"/documents/{doc_id}/approve", headers=AUTH).status_code == 409
    r = client.patch(f"/documents/{doc_id}/fields", headers=AUTH, json={"changes": {"subtotal": "1"}})
    assert r.status_code == 409  # onaylı belgeler dondurulur
    actions = [a["action"] for a in client.get(f"/documents/{doc_id}/audit", headers=AUTH).json()]
    assert "approved" in actions and "ingested" in actions


def test_reject_flow(client, pdfs):
    doc_id = upload(client, pdfs[5][1]).json()["id"]
    r = client.post(f"/documents/{doc_id}/reject?reason=yanl%C4%B1%C5%9F", headers=AUTH)
    assert r.json()["status"] == "rejected"
    audit = client.get(f"/documents/{doc_id}/audit", headers=AUTH).json()
    assert next(a for a in audit if a["action"] == "rejected")["new"] == "yanlış"


def test_auto_approved_documents_cannot_be_edited(client, pdfs):
    doc_id = upload(client, pdfs[1][1]).json()["id"]
    r = client.patch(f"/documents/{doc_id}/fields", headers=AUTH, json={"changes": {"seller_name": "X"}})
    assert r.status_code == 409


def test_duplicate_upload_is_flagged_and_rejected_original_frees_the_number(client, pdfs):
    first = upload(client, pdfs[1][1]).json()
    dup = upload(client, pdfs[11][1]).json()
    assert dup["status"] == "pending_review"
    assert "duplicate_document" in {i["code"] for i in dup["issues"]}
    assert first["status"] == "auto_approved"  # önceki belge etkilenmez


def test_webhook_stores_source_reference_and_actor(client, pdfs):
    r = client.post(
        "/webhooks/document", headers=AUTH, data={"source_ref": "mail-123"},
        files={"file": ("ek.pdf", pdfs[1][1], "application/pdf")},
    )  # fmt: skip
    assert r.status_code == 201 and r.json()["source_ref"] == "mail-123"
    audit = client.get(f"/documents/{r.json()['id']}/audit", headers=AUTH).json()
    assert audit[0]["actor"] == "n8n"


def test_stats(client, pdfs):
    upload(client, pdfs[1][1])
    upload(client, pdfs[5][1])
    upload(client, pdfs[9][1])
    s = client.get("/stats", headers=AUTH).json()
    assert s["processed"] == 3 and s["auto_approved"] == 1 and s["pending_review"] == 2
    assert s["auto_approval_rate"] == pytest.approx(1 / 3, abs=1e-3)


def test_xlsx_export_has_three_formatted_sheets(client, pdfs):
    upload(client, pdfs[1][1])  # otomatik onaylı -> dışa aktarılır
    pending = upload(client, pdfs[5][1]).json()["id"]  # bekleyen -> yalnızca inceleme sayfasında
    r = client.get("/export.xlsx", headers=AUTH)
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Belgeler", "Kalemler", "İnceleme Gerekenler"]
    assert wb["Belgeler"].max_row == 2 and wb["Belgeler"]["A1"].font.bold
    assert wb["Belgeler"].freeze_panes == "A2"
    assert wb["Kalemler"].max_row > 2
    review_ids = {row[0].value for row in wb["İnceleme Gerekenler"].iter_rows(min_row=2)}
    assert review_ids == {pending}


def test_csv_export_contains_only_approved_documents(client, pdfs):
    upload(client, pdfs[1][1])
    pending = upload(client, pdfs[5][1]).json()["id"]
    r = client.get("/export.csv", headers=AUTH)
    assert r.content.startswith(b"\xef\xbb\xbf")  # Excel için BOM
    lines = r.content.decode("utf-8-sig").strip().splitlines()
    assert len(lines) == 2 and not any(line.startswith(f"{pending},") for line in lines[1:])
    client.post(f"/documents/{pending}/approve", headers=AUTH)
    assert len(client.get("/export.csv", headers=AUTH).content.decode("utf-8-sig").strip().splitlines()) == 3


def test_export_neutralises_formula_injection(client, pdfs):
    doc_id = upload(client, pdfs[5][1]).json()["id"]
    client.patch(
        f"/documents/{doc_id}/fields",
        headers=AUTH,
        json={"changes": {"seller_name": "=HYPERLINK(1)"}},
    )
    client.post(f"/documents/{doc_id}/approve", headers=AUTH)
    csv_text = client.get("/export.csv", headers=AUTH).content.decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in csv_text


def test_data_is_written_to_sql_tables(env, pdfs):
    client, settings = env
    upload(client, pdfs[1][1])
    engine = create_engine(settings.database_url)
    with engine.connect() as conn:
        assert conn.execute(text("select count(*) from documents")).scalar() == 1
        assert conn.execute(text("select count(*) from line_items")).scalar() > 0
        assert conn.execute(text("select count(*) from audit_log")).scalar() >= 1


def test_ui_requires_login_and_login_sets_cookie(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    bad = client.post("/login", data={"token": "wrong"}, follow_redirects=False)
    assert bad.status_code == 401
    ok = client.post("/login", data={"token": TOKEN}, follow_redirects=False)
    assert ok.status_code == 303
    assert (
        "httponly" in ok.headers["set-cookie"].lower()
        and "samesite=strict" in ok.headers["set-cookie"].lower()
    )


def test_ui_review_screen_highlights_and_saves_corrections(client, pdfs):
    body = upload(client, pdfs[5][1]).json()
    doc_id = body["id"]
    client.post("/login", data={"token": TOKEN})
    page = client.get(f"/ui/documents/{doc_id}")
    assert page.status_code == 200
    html = page.text
    assert f"/documents/{doc_id}/preview.png" in html and f"/documents/{doc_id}/pdf" in html
    assert "border-red-400" in html  # sorunlu alanlar vurgulanır
    assert "Onayla" in html and "Reddet" in html
    true_subtotal = sum(i["total"]["value"] for i in body["extraction"]["items"])
    r = client.post(
        f"/ui/documents/{doc_id}/save",
        data={"f__subtotal": f"{true_subtotal:.2f}"},
        follow_redirects=False,
    )
    assert r.status_code == 303 and "g%C3%BCncellendi" in r.headers["location"]
    r = client.post(f"/ui/documents/{doc_id}/approve", data={}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get(f"/documents/{doc_id}", headers=AUTH).json()["status"] == "approved"
    audit = client.get(f"/documents/{doc_id}/audit", headers=AUTH).json()
    assert {"field_edited", "approved"} <= {a["action"] for a in audit}
    assert next(a for a in audit if a["action"] == "approved")["actor"] == "reviewer"


def test_ui_dashboard_shows_stats_and_queue(client, pdfs):
    upload(client, pdfs[1][1])
    upload(client, pdfs[5][1])
    client.post("/login", data={"token": TOKEN})
    html = client.get("/belgeler").text
    assert "Otomatik onay oranı" in html and "İşlenen belge" in html
    assert "İnceleme bekliyor" in html and "Otomatik onaylı" in html


def test_ui_escapes_document_content(client, pdfs):
    doc_id = upload(client, pdfs[5][1]).json()["id"]
    client.patch(
        f"/documents/{doc_id}/fields",
        headers=AUTH,
        json={"changes": {"seller_name": "<script>alert(1)</script>"}},
    )
    client.post("/login", data={"token": TOKEN})
    html = client.get(f"/ui/documents/{doc_id}").text
    assert "<script>alert(1)</script>" not in html


def test_ui_reject_button(client, pdfs):
    doc_id = upload(client, pdfs[5][1]).json()["id"]
    client.post("/login", data={"token": TOKEN})
    r = client.post(f"/ui/documents/{doc_id}/reject", follow_redirects=False)
    assert r.status_code == 303
    assert client.get(f"/documents/{doc_id}", headers=AUTH).json()["status"] == "rejected"


def test_preview_png_is_rendered_for_text_and_scanned_pdfs(client, pdfs):
    for idx in (1, 9):  # metin PDF'i ve tarama
        doc_id = upload(client, pdfs[idx][1]).json()["id"]
        r = client.get(f"/documents/{doc_id}/preview.png", headers=AUTH)
        assert r.status_code == 200 and r.content.startswith(b"\x89PNG")
    assert client.get("/documents/999/preview.png", headers=AUTH).status_code == 404
    assert client.get(f"/documents/{doc_id}/preview.png").status_code == 401
