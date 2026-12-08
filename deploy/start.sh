#!/usr/bin/env bash
# Tek konteynerli canlı demo: e-posta servisi (iç) + panel (dış, $PORT) + açılışta örnek veri yükleme.
# Barındırma platformları $PORT verir (Render 10000, HF 7860...); yoksa 8000 kullanılır.
set -euo pipefail

: "${API_TOKEN:?API_TOKEN tanımlı olmalı (demo için herkese açık bir şifre de olabilir)}"
PORT="${PORT:-8000}"
export EMAIL_AGENT_URL="${EMAIL_AGENT_URL:-http://127.0.0.1:8001}"

# E-posta servisi yalnızca konteyner içinden erişilebilir (127.0.0.1); dışarı açılan tek port panelinki.
uvicorn emailagent.app:create_app --factory --host 127.0.0.1 --port 8001 --log-level warning &
EMAIL_PID=$!
uvicorn docproc.app:create_app --factory --host 0.0.0.0 --port "$PORT" --log-level warning &
PANEL_PID=$!

# Açılışta örnek veri (ücretsiz katmanlarda disk geçicidir). Başarısız olsa bile panel çalışmaya devam eder.
if [ "${DEMO_AUTOSEED:-0}" = "1" ]; then
  (python -m docproc.seed_demo || echo "Uyarı: demo verisi yüklenemedi; panel boş açılabilir.") &
fi

trap 'kill "$EMAIL_PID" "$PANEL_PID" 2>/dev/null || true' TERM INT
# İki servisten biri düşerse konteyner de çıkar; platform yeniden başlatır.
set +e
wait -n "$EMAIL_PID" "$PANEL_PID"
code=$?
kill "$EMAIL_PID" "$PANEL_PID" 2>/dev/null
exit "$code"
