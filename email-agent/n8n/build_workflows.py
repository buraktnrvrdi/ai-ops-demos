"""n8n akışlarının JSON dışa aktarımlarını üretir (``make n8n-build``).

Akışlar elle düzenlenebilir JSON yerine burada tanımlanır; böylece düğüm adları, kimlikler ve
bağlantılar tutarlı kalır. Çıktılar bu klasördeki 01-04 numaralı .json dosyalarıdır ve
``make n8n-import`` ile n8n'e aktarılır.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

HERE = Path(__file__).parent
NS = uuid.UUID("5f0f8a3e-3c1a-4b8e-9a77-6a0d2c1e9b10")  # sabit kimlikler için

MAILPIT = "http://mailpit:8025"
EMAIL_AGENT = "http://email-agent:8001"
DOC_PROCESSING = "http://doc-processing:8000"
AUTH_HEADER = {
    "sendHeaders": True,
    "headerParameters": {"parameters": [{"name": "Authorization", "value": "=Bearer {{ $env.API_TOKEN }}"}]},
}

IDS = {
    "triyaj": "aiOpsTriyaj00001",
    "ozet": "aiOpsOzet0000002",
    "ek": "aiOpsEkIsleme003",
    "hata": "aiOpsHataAkisi04",
}


def node(wf: str, name: str, type_: str, version: float, x: int, y: int, **params) -> dict:
    n = {
        "id": str(uuid.uuid5(NS, f"{wf}/{name}")),
        "name": name,
        "type": type_,
        "typeVersion": version,
        "position": [x, y],
        "parameters": params,
    }
    if type_ == "n8n-nodes-base.webhook":
        n["webhookId"] = str(uuid.uuid5(NS, f"{wf}/{name}/webhook"))
    return n


def http(wf, name, x, y, method, url, *, auth=False, json_body=None, **extra) -> dict:
    params = {"method": method, "url": url, "options": extra.pop("options", {})}
    if auth:
        params |= AUTH_HEADER
    if json_body is not None:
        params |= {"sendBody": True, "specifyBody": "json", "jsonBody": json_body}
    params |= extra
    return node(wf, name, "n8n-nodes-base.httpRequest", 4.2, x, y, **params)


def code(wf, name, x, y, js: str, each: bool = False) -> dict:
    params = {"jsCode": js.strip()}
    if each:
        params["mode"] = "runOnceForEachItem"
    return node(wf, name, "n8n-nodes-base.code", 2, x, y, **params)


def connect(*pairs: tuple[str, str]) -> dict:
    out: dict = {}
    for src, dst in pairs:
        out.setdefault(src, {"main": [[]]})["main"][0].append({"node": dst, "type": "main", "index": 0})
    return out


def workflow(key: str, name: str, nodes: list[dict], connections: dict, error_wf: bool = True) -> dict:
    settings = {"executionOrder": "v1", "timezone": "Europe/Istanbul", "saveManualExecutions": True}
    if error_wf:
        settings["errorWorkflow"] = IDS["hata"]
    return {
        "id": IDS[key],
        "name": name,
        "active": False,
        "nodes": nodes,
        "connections": connections,
        "settings": settings,
        "pinData": {},
        "tags": [],
        "meta": {"templateCredsSetupCompleted": True},
    }


# ---- 01: e-posta triyajı -------------------------------------------------------------------
def triage() -> dict:
    wf = "triyaj"
    prepare_js = """
// Mailpit mesajını e-posta servisinin beklediği biçime çevirir. Gövde 20.000 karakterle sınırlanır.
const m = $json;
const from = m.From || {};
return {
  json: {
    message_id: m.MessageID || m.ID,
    mailpit_id: m.ID,
    subject: m.Subject || '(konu yok)',
    body: (m.Text || '').slice(0, 20000),
    html: (m.HTML || '').slice(0, 100000) || null,  // insanın gördüğü HTML; servis modele bunun görünen metnini verir
    sender: from.Name ? `${from.Name} <${from.Address}>` : (from.Address || null),
    received_at: m.Date,
    attachments: (m.Attachments || []).map(a => a.FileName),
  },
};
"""
    pdf_js = """
// Yalnızca PDF eki olan ve ilk kez işlenen e-postalar ek akışına gider.
return $input.all()
  .filter(i => i.json.has_pdf_attachments && !i.json.duplicate)
  .map(i => ({ json: { email_id: i.json.email_id, mailpit_id: i.json.mailpit_id } }));
"""
    nodes = [
        node(wf, "Her dakika kontrol et", "n8n-nodes-base.scheduleTrigger", 1.2, 0, 0,
             rule={"interval": [{"field": "minutes", "minutesInterval": 1}]}),
        node(wf, "Elle çalıştır", "n8n-nodes-base.manualTrigger", 1, 0, 200),
        http(wf, "Okunmamış e-postaları getir", 240, 100, "GET",
             f"{MAILPIT}/api/v1/search",
             sendQuery=True,
             queryParameters={"parameters": [
                 # şirket içi adresler (ör. günlük rapor) triyaja girmez
                 {"name": "query", "value": "is:unread -from:marmaragida.example"},
                 {"name": "limit", "value": "25"},
             ]}),
        node(wf, "E-postaları ayır", "n8n-nodes-base.splitOut", 1, 480, 100,
             fieldToSplitOut="messages", options={}),
        http(wf, "E-posta ayrıntısını getir", 720, 100, "GET", f"={MAILPIT}/api/v1/message/{{{{ $json.ID }}}}"),
        code(wf, "Analiz isteğini hazırla", 960, 100, prepare_js, each=True),
        http(wf, "Analiz et ve taslağı kaydet", 1200, 100, "POST", f"{EMAIL_AGENT}/emails/process",
             auth=True, json_body="={{ JSON.stringify($json) }}"),
        http(wf, "Okundu olarak işaretle", 1440, 0, "PUT", f"{MAILPIT}/api/v1/messages",
             json_body='={{ JSON.stringify({ IDs: [$json.mailpit_id], Read: true }) }}'),
        code(wf, "PDF eki olanları seç", 1440, 220, pdf_js),
        http(wf, "Ek işleme akışına gönder", 1680, 220, "POST", "http://127.0.0.1:5678/webhook/ek-isleme",
             json_body="={{ JSON.stringify($json) }}"),
    ]  # fmt: skip
    connections = connect(
        ("Her dakika kontrol et", "Okunmamış e-postaları getir"),
        ("Elle çalıştır", "Okunmamış e-postaları getir"),
        ("Okunmamış e-postaları getir", "E-postaları ayır"),
        ("E-postaları ayır", "E-posta ayrıntısını getir"),
        ("E-posta ayrıntısını getir", "Analiz isteğini hazırla"),
        ("Analiz isteğini hazırla", "Analiz et ve taslağı kaydet"),
        ("Analiz et ve taslağı kaydet", "Okundu olarak işaretle"),
        ("Analiz et ve taslağı kaydet", "PDF eki olanları seç"),
        ("PDF eki olanları seç", "Ek işleme akışına gönder"),
    )
    return workflow("triyaj", "01 - E-posta triyajı", nodes, connections)


# ---- 02: günlük özet -----------------------------------------------------------------------
def digest() -> dict:
    wf = "ozet"
    file_js = """
// Servisin ürettiği HTML raporu dosyaya yazılabilir bir ikili veriye çevirir.
const d = $json;
return {
  json: { tarih: d.tarih, toplam: d.toplam },
  binary: {
    data: {
      data: Buffer.from(d.html, 'utf8').toString('base64'),
      mimeType: 'text/html',
      fileName: `gunluk-ozet-${d.tarih}.html`,
    },
  },
};
"""
    mail_body = (
        "={{ JSON.stringify({ From: { Email: 'rapor@marmaragida.example', Name: 'Otomasyon Raporu' }, "
        "To: [{ Email: 'operasyon@marmaragida.example', Name: 'Operasyon Ekibi' }], "
        "Subject: 'Günlük e-posta özeti - ' + $json.tarih, HTML: $json.html }) }}"
    )
    nodes = [
        node(wf, "Her gün 18:00", "n8n-nodes-base.scheduleTrigger", 1.2, 0, 0,
             rule={"interval": [{"field": "cronExpression", "expression": "0 18 * * *"}]}),
        node(wf, "Elle çalıştır", "n8n-nodes-base.manualTrigger", 1, 0, 200),
        http(wf, "Günlük özeti al", 240, 100, "GET",
             f"={EMAIL_AGENT}/digest?tarih={{{{ $now.setZone('Europe/Istanbul').toFormat('yyyy-MM-dd') }}}}",
             auth=True),
        code(wf, "HTML dosyasını hazırla", 480, 0, file_js, each=True),
        node(wf, "Raporu diske yaz", "n8n-nodes-base.readWriteFile", 1, 720, 0,
             operation="write", fileName="=/raporlar/gunluk-ozet-{{ $json.tarih }}.html",
             dataPropertyName="data", options={}),
        # Mailpit yerel test sunucusudur: rapor dışarı çıkmaz, yalnızca Mailpit gelen kutusunda görünür.
        http(wf, "Özeti Mailpit'e bırak", 480, 220, "POST", f"{MAILPIT}/api/v1/send", json_body=mail_body),
    ]  # fmt: skip
    connections = connect(
        ("Her gün 18:00", "Günlük özeti al"),
        ("Elle çalıştır", "Günlük özeti al"),
        ("Günlük özeti al", "HTML dosyasını hazırla"),
        ("HTML dosyasını hazırla", "Raporu diske yaz"),
        ("Günlük özeti al", "Özeti Mailpit'e bırak"),
    )
    return workflow("ozet", "02 - Günlük özet raporu", nodes, connections)


# ---- 03: PDF eki -> evrak işleme -----------------------------------------------------------
def attachments() -> dict:
    wf = "ek"
    list_js = """
// E-postadaki PDF eklerini listeler; her ek ayrı bir öğe olur.
const msg = $input.first().json;
const req = $('Ek işleme isteği').first().json.body;
return (msg.Attachments || [])
  .filter(a => a.ContentType === 'application/pdf' || (a.FileName || '').toLowerCase().endsWith('.pdf'))
  .map(a => ({ json: { email_id: req.email_id, mailpit_id: req.mailpit_id, part_id: a.PartID, filename: a.FileName } }));
"""
    name_js = """
// Mailpit'ten inen ikili veride dosya adı yok; adı olmayan veri multipart'ta dosya olarak gitmez.
const meta = $('PDF eklerini listele').all();
return $input.all().map((item, i) => {
  item.binary.data.fileName = meta[i].json.filename;
  item.binary.data.mimeType = 'application/pdf';
  return item;
});
"""
    link_body = (
        "={{ JSON.stringify({ filename: $('PDF eklerini listele').item.json.filename, "
        "document_id: $json.id, document_status: $json.status, needs_review: $json.needs_review }) }}"
    )
    nodes = [
        node(wf, "Ek işleme isteği", "n8n-nodes-base.webhook", 2, 0, 0,
             httpMethod="POST", path="ek-isleme", responseMode="onReceived", options={}),
        http(wf, "E-postayı getir", 240, 0, "GET",
             f"={MAILPIT}/api/v1/message/{{{{ $json.body.mailpit_id }}}}"),
        code(wf, "PDF eklerini listele", 480, 0, list_js),
        http(wf, "PDF'i indir", 720, 0, "GET",
             f"={MAILPIT}/api/v1/message/{{{{ $json.mailpit_id }}}}/part/{{{{ $json.part_id }}}}",
             options={"response": {"response": {"responseFormat": "file", "outputPropertyName": "data"}}}),
        code(wf, "Dosya adını ayarla", 960, 0, name_js),
        http(wf, "Evrak işlemeye gönder", 1200, 0, "POST", f"{DOC_PROCESSING}/webhooks/document", auth=True,
             sendBody=True, contentType="multipart-form-data",
             bodyParameters={"parameters": [
                 {"parameterType": "formBinaryData", "name": "file", "inputDataFieldName": "data"},
                 {"name": "source_ref", "value": "=email:{{ $('PDF eklerini listele').item.json.email_id }}"},
             ]}),
        http(wf, "Sonucu e-posta kaydına bağla", 1440, 0, "POST",
             f"={EMAIL_AGENT}/emails/{{{{ $('PDF eklerini listele').item.json.email_id }}}}/attachments",
             auth=True, json_body=link_body),
    ]  # fmt: skip
    connections = connect(
        ("Ek işleme isteği", "E-postayı getir"),
        ("E-postayı getir", "PDF eklerini listele"),
        ("PDF eklerini listele", "PDF'i indir"),
        ("PDF'i indir", "Dosya adını ayarla"),
        ("Dosya adını ayarla", "Evrak işlemeye gönder"),
        ("Evrak işlemeye gönder", "Sonucu e-posta kaydına bağla"),
    )
    return workflow("ek", "03 - PDF ekini evrak işlemeye gönder", nodes, connections)


# ---- 04: hata akışı ------------------------------------------------------------------------
def errors() -> dict:
    wf = "hata"
    body = (
        "={{ JSON.stringify({ workflow: $json.workflow.name, node: $json.execution.lastNodeExecuted, "
        "message: String($json.execution.error.message || 'bilinmeyen hata').slice(0, 2000) }) }}"
    )
    nodes = [
        node(wf, "Hata yakalandı", "n8n-nodes-base.errorTrigger", 1, 0, 0),
        http(wf, "Hatayı servise kaydet", 240, 0, "POST", f"{EMAIL_AGENT}/errors", auth=True, json_body=body),
    ]
    return workflow("hata", "04 - Hata akışı", nodes, connect(("Hata yakalandı", "Hatayı servise kaydet")),
                    error_wf=False)  # fmt: skip


def main() -> None:
    files = {
        "01-email-triage.json": triage(),
        "02-daily-digest.json": digest(),
        "03-attachment-to-doc-processing.json": attachments(),
        "04-error-handler.json": errors(),
    }
    for name, wf in files.items():
        (HERE / name).write_text(json.dumps(wf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"yazıldı: {name} ({len(wf['nodes'])} düğüm)")


if __name__ == "__main__":
    main()
