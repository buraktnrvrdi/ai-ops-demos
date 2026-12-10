#!/bin/sh
# Postgres ilk açılışta (boş veri biriminde) bir kez çalışır: ikinci veritabanını yaratır.
# Panel "app", e-posta servisi "email" veritabanını kullanır (ayrı veritabanı: tablo adları karışmaz,
# ayrı geri yüklenebilir).
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE DATABASE email OWNER "$POSTGRES_USER";
SQL
