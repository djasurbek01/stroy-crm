#!/bin/sh
# Выполняется НА СЕРВЕРЕ от root. Вызывается из deploy.sh, руками обычно не нужен.
# Порядок: копия базы -> сохранить текущую версию -> распаковать новую -> миграции -> перезапуск -> проверка.
# Если миграция или проверка не прошли, возвращает прежнюю версию кода и, если базу успели изменить, прежнюю базу.
#
# Использование: remote-deploy.sh ПАПКА ПРОГРАММА ПОРТ АРХИВ BUILD
set -eu

APP_DIR="$1"; SERVICE="$2"; PORT="$3"; ARCHIVE="$4"; BUILD="$5"
cd "$APP_DIR"
set -a; . ./.env; set +a
as_app() { sudo -u stroy env STROY_SECRET="$STROY_SECRET" STROY_DB="$STROY_DB" STROY_STORAGE="$STROY_STORAGE" "$@"; }
rev() { as_app venv/bin/python -c "
import sqlite3,sys
try:
    print(sqlite3.connect('file:${APP_DIR}/data/stroy.db?mode=ro', uri=True).execute('select version_num from alembic_version').fetchone()[0])
except Exception:
    print('none')"; }

STAMP=$(date +%Y%m%d-%H%M%S)
mkdir -p releases backups
chown stroy:stroy backups

# Первая установка: кода и базы ещё нет, копировать и откатывать нечего
FIRST=0
[ -f app/main.py ] || FIRST=1

BACKUP=""
OLD_REV=none
if [ "$FIRST" = 0 ]; then
  echo "1/6 резервная копия перед выкладкой"
  as_app venv/bin/python -m app.backup create --to "$APP_DIR/backups"
  BACKUP=$(ls -t backups/stroy-*.tar.gz | head -1)
  OLD_REV=$(rev)

  echo "2/6 сохраняю текущую версию (releases/$STAMP)"
  mkdir "releases/$STAMP"
  cp -a app migrations alembic.ini "releases/$STAMP/"
else
  echo "1-2/6 первая установка: копировать пока нечего"
fi

rollback() {
  echo "!! ОТКАТ: $1"
  supervisorctl stop "$SERVICE" >/dev/null 2>&1 || true
  if [ "$FIRST" = 1 ]; then
    echo "   это была первая установка, откатываться некуда. Смотрите $APP_DIR/data/app.log"
    exit 1
  fi
  rm -rf app migrations
  cp -a "releases/$STAMP/app" "releases/$STAMP/migrations" "releases/$STAMP/alembic.ini" .
  chown -R stroy:stroy app migrations alembic.ini
  NEW_REV=$(rev)
  if [ "$NEW_REV" != "$OLD_REV" ]; then
    echo "   схема базы изменилась ($OLD_REV -> $NEW_REV), возвращаю базу из копии $BACKUP"
    TMP=$(mktemp -d)
    tar -xzf "$BACKUP" -C "$TMP" stroy.db
    rm -f data/stroy.db data/stroy.db-wal data/stroy.db-shm
    cp "$TMP/stroy.db" data/stroy.db
    chown stroy:stroy data/stroy.db
    rm -rf "$TMP"
  fi
  supervisorctl start "$SERVICE" >/dev/null 2>&1 || true
  sleep 4
  if curl -fsS -m 5 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    echo "   прежняя версия снова работает"
  else
    echo "   ВНИМАНИЕ: прежняя версия не отвечает, нужна ручная проверка"
  fi
  exit 1
}

echo "3/6 распаковываю новую версию"
rm -rf app migrations
tar -xf "$ARCHIVE" -C "$APP_DIR" --strip-components=2
echo "$BUILD" > app/BUILD
chown -R stroy:stroy app migrations alembic.ini

echo "4/6 миграции базы ($OLD_REV -> head)"
as_app venv/bin/alembic upgrade head || rollback "миграция не применилась"

echo "5/6 перезапуск $SERVICE"
supervisorctl restart "$SERVICE" >/dev/null || rollback "не удалось перезапустить"

echo "6/6 проверка работоспособности"
OK=0
for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
  sleep 2
  if curl -fsS -m 5 "http://127.0.0.1:$PORT/health" | grep -q '"status":"ok"'; then OK=1; break; fi
done
[ "$OK" = 1 ] || rollback "после перезапуска приложение не отвечает"

NEW_REV=$(rev)
echo "ГОТОВО: версия $BUILD, схема базы $NEW_REV, копия перед выкладкой: $BACKUP"
# хранить 5 последних сохранённых версий
ls -dt releases/*/ 2>/dev/null | tail -n +6 | xargs -r rm -rf
