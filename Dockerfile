# doc-processing ve email-agent servisleri için ortak imaj (komut docker-compose'da seçilir).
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

# Root olmayan kullanıcı; veriler /app/data birimine yazılır
RUN useradd --create-home --uid 1000 app && mkdir -p /app/data && chown app /app/data
USER app

EXPOSE 8000 8001
