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

TEST_DB="${TEST_DB_NAME:-tarladan_test}"

docker compose up -d --wait db

if ! docker compose exec -T db \
  psql -U "$POSTGRES_USER" -d postgres -tAc \
  "SELECT 1 FROM pg_database WHERE datname = '${TEST_DB}'" \
  | grep -q 1; then
  docker compose exec -T db createdb -U "$POSTGRES_USER" "$TEST_DB"
fi

TEST_DATABASE_URL="postgresql+psycopg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:${POSTGRES_PORT:-5433}/${TEST_DB}"

DATABASE_URL="$TEST_DATABASE_URL" uv run alembic upgrade head
DATABASE_URL="$TEST_DATABASE_URL" uv run pytest "$@"
