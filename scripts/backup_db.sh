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

BACKUP_DIR="${BACKUP_DIR:-backups}"
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR" 2>/dev/null || true
umask 077

docker compose up -d --wait db

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
target="${BACKUP_DIR}/tarladan_${stamp}.dump"
tmp="${target}.tmp"
cleanup() {
  rm -f "$tmp"
}
trap cleanup EXIT

docker compose exec -T db \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner \
  > "$tmp"

mv "$tmp" "$target"
trap - EXIT

if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$target" > "${target}.sha256"
else
  shasum -a 256 "$target" > "${target}.sha256"
fi

echo "Veritabanı yedeği oluşturuldu: ${target}"
echo "Özet dosyası: ${target}.sha256"
echo "Bu dosyayı sunucu dışındaki güvenli konuma kopyalayın (bkz. docs/yedekleme-ve-geri-yukleme.md)."
