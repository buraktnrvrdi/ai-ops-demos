# doc-processing ve email-agent servisleri için ortak imaj.
#  - docker-compose: her servis kendi komutunu seçer.
#  - Tek başına (docker run / barındırma): varsayılan komut deploy/start.sh, ikisini birden başlatır.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/doc-processing:/app/email-agent

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY shared shared
COPY doc-processing/docproc doc-processing/docproc
COPY email-agent/emailagent email-agent/emailagent
COPY email-agent/knowledge email-agent/knowledge
# Örnek veri (canlı demo açılışta yükler): 30 PDF + 60 e-posta; etiketler (ground truth) imajda yok
COPY sample-data/documents sample-data/documents
COPY sample-data/emails/emails.json sample-data/emails/emails.json
COPY deploy deploy

# Root olmayan kullanıcı; veriler /app/data birimine yazılır
RUN useradd --create-home --uid 1000 app && mkdir -p /app/data && chown app /app/data
USER app

EXPOSE 8000
CMD ["bash", "deploy/start.sh"]
