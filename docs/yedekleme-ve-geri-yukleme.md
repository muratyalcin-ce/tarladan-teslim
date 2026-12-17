# Veritabanı yedekleme ve geri yükleme

İsterler Raporu NFR-5.2.7: veritabanının **günlük yedeği sunucu dışında**
saklanmalı ve pilottan önce en az bir yedekten geri yükleme denenmelidir.
Tek başına Docker volume'ü yedek sayılmaz.

## Yerel yedek oluşturma

```bash
make backup
# veya:
BACKUP_DIR=/tmp/tarladan-backups ./scripts/backup_db.sh
```

Script, çalışan `db` servisinden `pg_dump --format=custom --no-owner` ile yedek
alır, `backups/` altına zaman damgalı `.dump` ve `.sha256` dosyası yazar.
`backups/` git dışındadır; dosya izinleri yalnız sahibin okuyabileceği şekilde
ayarlanır.

## Sunucuda günlük yedek

Pilot sunucusunda bu komutu her gün (örneğin 03:00 UTC) bir cron/systemd timer
ile çalıştırın. Yedekleri **sunucu dışına** kopyalamak için kurumun seçtiği
depolama kullanılmalıdır: Oracle Object Storage, ayrı bir sunucuya `rsync`/`scp`
veya kurumsal yedek alanı. Depolama kimlik bilgileri depoya ve `.env` dosyasına
yazılmamalı; sunucu ortam değişkeni veya yalnız sunucudaki bir kimlik dosyası
kullanılmalıdır.

Örnek cron satırı (yolu ve dış aktarım komutunu sunucuya göre uyarlayın):

```cron
0 3 * * * cd /opt/tarladan-teslim && ./scripts/backup_db.sh >> /var/log/tarladan-backup.log 2>&1 && <dis-aktarim-komutu>
```

Yedekler şifreli/erişim kısıtlı bir konumda tutulmalı ve en az 30 gün
saklanmalıdır; eski dosyaların silinmesi için depolama tarafında yaşam döngüsü
kuralı tanımlanmalıdır.

## Geri yükleme denemesi (pilottan önce zorunlu)

Geri yükleme çalışan veritabanının üzerine yapılmaz. Geçici bir veritabanında
denenir:

```bash
# 1) Yedeği bir test konteynerine/veritabanına yükle
docker compose exec -T db createdb -U "$POSTGRES_USER" tarladan_restore_test
docker compose exec -T db pg_restore -U "$POSTGRES_USER" -d tarladan_restore_test \
  --no-owner < backups/tarladan_YYYYMMDDTHHMMSSZ.dump

# 2) Temel doğrulamalar
docker compose exec -T db psql -U "$POSTGRES_USER" -d tarladan_restore_test \
  -c "SELECT count(*) FROM users;" \
  -c "SELECT count(*) FROM groups;" \
  -c "SELECT count(*) FROM orders;"

# 3) Test veritabanını kaldır
docker compose exec -T db dropdb -U "$POSTGRES_USER" tarladan_restore_test
```

Geri yükleme denemesinin tarihini, yedeğin adını ve doğrulama sonuçlarını
`TODO.md` veya pilot gözlem notlarına kaydedin. Gerçek bir geri yükleme
gerektiğinde önce mevcut veritabanının yeni bir yedeği alınmalıdır.

## Kontrol listesi

- [ ] `make backup` yerelde başarılı ve `.sha256` doğrulaması geçiyor.
- [ ] Sunucuda günlük zamanlanmış görev çalışıyor.
- [ ] Yedek dosyası sunucu dışındaki konumda görünüyor.
- [ ] Pilottan önce en az bir geri yükleme denemesi yapıldı ve kaydedildi.
