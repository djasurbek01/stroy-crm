#!/bin/sh
# Создаёт тестовую копию Стройки на сервере: /opt/stroy-crm-staging, порт 8001, доступна только с самого сервера.
# Использует те же библиотеки (venv боевой версии по ссылке), но отдельные база, файлы и секрет.
set -eu

BASE=/opt/stroy-crm-staging
PROD=/opt/stroy-crm
[ -d "$PROD/venv" ] || { echo "Нет $PROD/venv, нечего подключать"; exit 1; }

mkdir -p "$BASE/data/storage" "$BASE/releases" "$BASE/backups"
ln -sfn "$PROD/venv" "$BASE/venv"
if [ ! -f "$BASE/.env" ]; then
  umask 077
  printf 'STROY_SECRET=%s\nSTROY_DB=sqlite:///%s/data/stroy.db\nSTROY_STORAGE=%s/data/storage\n' \
    "$(openssl rand -hex 32)" "$BASE" "$BASE" > "$BASE/.env"
fi
id stroy >/dev/null 2>&1 || useradd --system --home "$PROD" --shell /usr/sbin/nologin stroy
chown -R stroy:stroy "$BASE"
chmod 600 "$BASE/.env"

# Заготовка кода, чтобы первая выкладка могла сохранить «прежнюю версию»
for d in app migrations; do mkdir -p "$BASE/$d"; done
[ -f "$BASE/alembic.ini" ] || printf '[alembic]\nscript_location = migrations\nprepend_sys_path = .\n' > "$BASE/alembic.ini"

# supervisor сам .env не читает, поэтому значения переносим в его конфиг (файл закрыт правами 600)
set -a; . "$BASE/.env"; set +a
cat > /etc/supervisor/conf.d/stroy_crm_staging.conf <<EOF
[program:stroy_crm_staging]
directory=$BASE
command=$BASE/venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8001
user=stroy
autostart=false
autorestart=true
environment=STROY_ENV="staging",STROY_SECRET="$STROY_SECRET",STROY_DB="$STROY_DB",STROY_STORAGE="$STROY_STORAGE"
stdout_logfile=$BASE/data/app.log
stderr_logfile=$BASE/data/app.log
EOF
chmod 600 /etc/supervisor/conf.d/stroy_crm_staging.conf
supervisorctl reread >/dev/null
supervisorctl add stroy_crm_staging >/dev/null 2>&1 || true
echo "staging подготовлен: $BASE (порт 8001, только 127.0.0.1)"
