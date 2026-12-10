#!/bin/sh
# Geri yükleme: mevcut veri SİLİNİR, yedeğin alındığı ana dönülür.
#   docker compose --env-file .env.prod -f docker-compose.prod.yml stop doc-processing email-agent backup caddy
#   docker compose --env-file .env.prod -f docker-compose.prod.yml --profile restore run --rm restore /backups/yedek-YYYYAAGG-SSDDSS.tar
#   docker compose --env-file .env.prod -f docker-compose.prod.yml up -d
set -eu
ARCHIVE="${1:?Kullanım: restore.sh /backups/yedek-....tar}"
export PGHOST="${PGHOST:-postgres}" PGUSER="${POSTGRES_USER:-aiops}" PGPASSWORD="${POSTGRES_PASSWORD:?POSTGRES_PASSWORD gerekli}"
[ -f "$ARCHIVE" ] || { echo "Yedek bulunamadı: $ARCHIVE" >&2; exit 1; }
work="$(mktemp -d)"
tar -C "$work" -xf "$ARCHIVE"
for db in app email; do
  pg_restore --list "$work/$db.dump" >/dev/null   # bozuk yedek veriye dokunmadan fark edilsin
done
for db in app email; do
  psql --dbname postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$db\" WITH (FORCE)" -c "CREATE DATABASE \"$db\""
  pg_restore --no-owner --dbname "$db" "$work/$db.dump"
  echo "$db veritabanı geri yüklendi."
done
find /data -mindepth 1 -delete
tar -C /data -xzf "$work/dosyalar.tar.gz"
echo "Dosyalar geri yüklendi. Servisleri başlatın: docker compose --env-file .env.prod -f docker-compose.prod.yml up -d"
