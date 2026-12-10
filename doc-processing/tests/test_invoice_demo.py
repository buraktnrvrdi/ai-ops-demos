import re

from fastapi.testclient import TestClient

from docproc import integrations
from docproc.app import create_app
from docproc.settings import Settings
from emailagent.app import create_app as create_email_app
from emailagent.settings import EmailSettings
from shared.llm import get_llm


def test_invoice_demo_opens_one_linked_email_and_invoice(tmp_path, monkeypatch):
    token = "demo-test"
    email_service = TestClient(
        create_email_app(
            llm=get_llm("mock"),
            settings=EmailSettings(token, f"sqlite:///{tmp_path / 'email.db'}", tmp_path / "drafts"),
        )
    )

    def request_email_service(method, url, token=None, body=None, timeout=10):
        path = url.removeprefix("http://email-agent")
        response = email_service.request(
            method, path, headers={"Authorization": f"Bearer {token}"}, json=body
        )
        assert response.is_success, response.text
        return response.content

    monkeypatch.setattr(integrations, "_request", request_email_service)
    settings = Settings(
        f"sqlite:///{tmp_path / 'panel.db'}",
        tmp_path / "uploads",
        token,
        email_agent_url="http://email-agent",
        demo_mode=True,
    )
    panel = TestClient(create_app(settings, llm=get_llm("mock")))
    panel.post("/login", data={"token": token})
    result = panel.post("/demo/fatura", follow_redirects=False)
    assert result.status_code == 303
    email_url = result.headers["location"].split("?")[0]
    assert email_url.startswith("/eposta/")

    email = panel.get(email_url)
    assert "Örnek tedarikçi e-postası" in email.text
    assert "Yanıt taslağı" in email.text and 'name="metin"' in email.text
    links = re.findall(r'href="(/ui/documents/\d+)"', email.text)
    assert len(links) == 1 and "Ekli faturayı aç" in email.text

    invoice = panel.get(links[0])
    assert "İnceleme bekliyor" in invoice.text
    assert "Kalem toplamı" in invoice.text and "uyuşmuyor." in invoice.text
    assert f'href="{email_url}"' in invoice.text and "Kaynak e-postayı aç" in invoice.text

    assert (
        panel.post("/demo/fatura", follow_redirects=False).headers["location"] == result.headers["location"]
    )
    assert re.findall(r'href="(/ui/documents/\d+)"', panel.get(email_url).text) == links
    assert len(list((tmp_path / "uploads").glob("*.pdf"))) == 1
    assert len(list((tmp_path / "drafts").glob("*.eml"))) == 1
