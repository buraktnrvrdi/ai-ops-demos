#!/bin/sh
# Yedek konteyneri: her gün BACKUP_AT saatinde (sunucu saati, varsayılan 03:30) veritabanlarını (pg_dump) ve
# yüklenen dosyaları /backups altına yazar; en yeni BACKUP_KEEP tanesini tutar.
#   Tek seferlik yedek:  docker compose -f docker-compose.prod.yml exec backup /backup.sh once
# Yedekler gerçek veri içerir: dosya izni 600, sunucu DIŞINA kopyalamayı unutmayın (bkz. docs/KURULUM.md).
set -eu

KEEP="${BACKUP_KEEP:-14}"
AT="${BACKUP_AT:-03:30}"
DIR=/backups
export PGHOST="${PGHOST:-postgres}" PGUSER="${POSTGRES_USER:-aiops}" PGPASSWORD="${POSTGRES_PASSWORD:?POSTGRES_PASSWORD gerekli}"

backup_once() {
  stamp="$(date +%Y%m%d-%H%M%S)"
  work="$DIR/.tmp-$stamp"
  mkdir -p "$work"
  umask 077
  for db in app email; do
    pg_dump --format=custom --no-owner "$db" > "$work/$db.dump"
  done
  tar -C /data -czf "$work/dosyalar.tar.gz" . 2>/dev/null || true   # yüklenen PDF'ler, taslaklar
  # Bozuk yedeği hemen fark et: dump'ın içindekiler okunabiliyor mu?
  for db in app email; do pg_restore --list "$work/$db.dump" >/dev/null
  done
  tar -C "$work" -cf "$DIR/yedek-$stamp.tar" app.dump email.dump dosyalar.tar.gz
  chmod 600 "$DIR/yedek-$stamp.tar"
  rm -rf "$work"
  ls -1t "$DIR"/yedek-*.tar 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f
  echo "$(date -Iseconds) yedek tamam: yedek-$stamp.tar ($(du -h "$DIR/yedek-$stamp.tar" | cut -f1))"
  date +%s > "$DIR/.son-basarili-yedek"
}

if [ "${1:-}" = "once" ]; then
  backup_once
  exit 0
fi

echo "Yedek zamanlayıcı başladı: her gün $AT, son $KEEP yedek tutulur."
while true; do
  now="$(date +%s)"
  target="$(date -d "today $AT" +%s 2>/dev/null || date -d "$AT" +%s)"
  [ "$target" -le "$now" ] && target=$((target + 86400))
  sleep $((target - now))
  backup_once || echo "$(date -Iseconds) YEDEK BAŞARISIZ" >&2
done
