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

DEMO_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@127.0.0.1:${POSTGRES_PORT:-5433}/${POSTGRES_DB}"
DATABASE_URL="$DEMO_DATABASE_URL" uv run python scripts/seed_demo.py "$@"
