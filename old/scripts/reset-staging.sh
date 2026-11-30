#!/bin/sh
# Очищает ТОЛЬКО тестовую копию (/opt/stroy-crm-staging): база и файлы, чтобы браузерный сценарий шёл с нуля.
# Боевая версия этим скриптом затронута быть не может: путь зашит, и есть проверка.
set -eu
BASE=/opt/stroy-crm-staging
[ -f "$BASE/.env" ] || { echo "Нет $BASE, сначала ./scripts/deploy.sh staging"; exit 1; }
case "$BASE" in /opt/stroy-crm-staging) ;; *) echo "Неверная папка"; exit 1 ;; esac

set -a; . "$BASE/.env"; set +a
case "$STROY_DB" in *stroy-crm-staging*) ;; *) echo "STROY_DB не от staging, останавливаюсь"; exit 1 ;; esac

supervisorctl stop stroy_crm_staging >/dev/null 2>&1 || true
rm -f "$BASE/data/stroy.db" "$BASE/data/stroy.db-wal" "$BASE/data/stroy.db-shm"
rm -rf "$BASE/data/storage"
mkdir -p "$BASE/data/storage"
chown -R stroy:stroy "$BASE/data"
cd "$BASE"
sudo -u stroy env STROY_SECRET="$STROY_SECRET" STROY_DB="$STROY_DB" STROY_STORAGE="$STROY_STORAGE" venv/bin/alembic upgrade head >/dev/null
supervisorctl start stroy_crm_staging >/dev/null
sleep 4
curl -fsS -m 5 http://127.0.0.1:8001/health
echo
echo "staging сброшен"
