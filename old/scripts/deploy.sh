#!/bin/bash
# Выкладка Стройки на сервер. Запускать из папки stroy-crm на своём компьютере (Git Bash).
#
#   ./scripts/deploy.sh staging     сначала на тестовую копию (порт 8001, только с самого сервера)
#   ./scripts/deploy.sh prod        потом на боевую
#
# Переменные: DEPLOY_HOST (по умолчанию root@155.212.208.173), DEPLOY_KEY (путь к ключу), SKIP_TESTS=1.
# Что делает: проверяет, что всё закоммичено и тесты зелёные, собирает архив из git, на сервере делает копию базы,
# сохраняет прежнюю версию, применяет миграции, перезапускает и проверяет. При сбое сам откатывает.
set -euo pipefail

TARGET="${1:-}"
HOST="${DEPLOY_HOST:-root@155.212.208.173}"
KEY="${DEPLOY_KEY:-$HOME/.ssh/id_ed25519}"
SSH=(ssh -i "$KEY" -o BatchMode=yes "$HOST")
SCP=(scp -i "$KEY" -o BatchMode=yes)

# Скрипты уходят на Linux: убираем возможные  (Windows) на лету
upload() { tr -d '' < "$1" | "${SSH[@]}" "cat > $2"; }

case "$TARGET" in
  prod)    APP_DIR=/opt/stroy-crm;         SERVICE=stroy_crm;         PORT=8000 ;;
  staging) APP_DIR=/opt/stroy-crm-staging; SERVICE=stroy_crm_staging; PORT=8001 ;;
  *) echo "Укажите куда: staging или prod"; exit 2 ;;
esac

cd "$(dirname "$0")/.."
ROOT="$(git rev-parse --show-toplevel)"

if [ -n "$(git status --porcelain -- . )" ]; then
  echo "Есть незакоммиченные изменения в stroy-crm. Сначала закоммитьте, выкладывается только то, что в git."
  exit 1
fi
BUILD="$(git rev-parse --short HEAD)"

if [ "${SKIP_TESTS:-0}" != "1" ]; then
  echo "== тесты"
  (cd backend && PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider -x)
fi

if [ "$TARGET" = prod ]; then
  echo "== на тестовой копии должна быть выложена эта же версия"
  CURRENT="$("${SSH[@]}" "cat /opt/stroy-crm-staging/app/BUILD 2>/dev/null || echo none")"
  if [ "$CURRENT" != "$BUILD" ] && [ "${SKIP_STAGING_CHECK:-0}" != "1" ]; then
    echo "На staging сейчас $CURRENT, а выкладывается $BUILD. Сначала: ./scripts/deploy.sh staging (и проверьте его)."
    echo "Если это осознанно: SKIP_STAGING_CHECK=1"
    exit 1
  fi
fi

if ! "${SSH[@]}" "test -d $APP_DIR"; then
  echo "== первая настройка $TARGET"
  upload scripts/setup-staging.sh /tmp/setup-staging.sh
  "${SSH[@]}" "sh /tmp/setup-staging.sh && rm -f /tmp/setup-staging.sh"
fi

ARCHIVE="$(mktemp -u).tar"
git -C "$ROOT" archive --format=tar HEAD stroy-crm/backend/app stroy-crm/backend/migrations stroy-crm/backend/alembic.ini -o "$ARCHIVE"
"${SCP[@]}" "$ARCHIVE" "$HOST:/tmp/stroy-release.tar"
upload scripts/remote-deploy.sh /tmp/remote-deploy.sh
rm -f "$ARCHIVE"

"${SSH[@]}" "sh /tmp/remote-deploy.sh $APP_DIR $SERVICE $PORT /tmp/stroy-release.tar $BUILD; code=\$?; rm -f /tmp/remote-deploy.sh /tmp/stroy-release.tar; exit \$code"
echo "Выложено: $TARGET, версия $BUILD"
