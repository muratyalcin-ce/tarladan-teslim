#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ ! -f .env ]]; then
  echo ".env bulunamadı. Önce .env.example dosyasını kopyalayın." >&2
  exit 1
fi

set -a
. ./.env
set +a

docker compose up -d --wait db

docker compose exec -T db \
  psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 \
  < scripts/seed_catalog.sql
