#!/usr/bin/env bash
# Автообновление: если в репозитории появился новый коммит — подтягиваем и пересобираем бота.
set -e
cd "$(dirname "$0")"
git fetch -q origin
if [ "$(git rev-parse HEAD)" != "$(git rev-parse '@{u}')" ]; then
  echo "$(date -u +%F\ %T) обновляю…"
  git pull -q --ff-only
  docker compose up -d --build
  docker image prune -f >/dev/null   # чистим старые образы, диск небольшой
fi
