# Pilot verisini silme ve anonimleştirme runbook'u

İsterler Raporu NFR-5.2.9: pilot verisi pilot bitiminden sonraki en geç 30 gün
içinde silinmeli ya da anonimleştirilmelidir. Bu adımlar pilot sorumlusu ve
altyapı sorumlusu tarafından birlikte yürütülür.

## Silme öncesi

1. Pilot sonuçları ve gerekli istatistikler dışa aktarıldı mı? (Yalnız toplu,
   kişisel veri içermeyen özetler saklanmalı.)
2. Son bir veritabanı yedeği alındı mı? Yedek de silme kapsamına girecekse
   saklama süresi ve yeri kaydedilmeli.
3. Silme tarihi, yürüten kişiler ve yöntem kaydedilmeli.

## Veritabanındaki pilot verisini silme

Uygulama trafiğini durdurduktan sonra (veya bakım penceresinde) bütün uygulama
tabloları boşaltılır. Silme geri alınamaz:

```bash
docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 <<'SQL'
TRUNCATE TABLE users, groups, group_pickup_days, memberships,
  catalog_products, harvest_lists, harvest_list_items, orders,
  order_items, delivery_codes, notifications
  RESTART IDENTITY CASCADE;
SQL
```

Silme sonrası doğrulama:

```sql
SELECT count(*) FROM users;
SELECT count(*) FROM groups;
SELECT count(*) FROM orders;
SELECT count(*) FROM notifications;
```

Tüm sayılar sıfır olmalıdır.

## Teknik kayıtlar

- Uygulama ve nginx günlükleri en çok 30 gün saklanacak şekilde döndürülmeli;
  silme tarihinde pilot dönemine ait günlük dosyaları da kaldırılmalı veya
  anonimleştirilmelidir.
- Yedek dosyaları da aynı saklama kuralına tabidir; süre sonunda güvenli biçimde
  silinmelidir.
- Silme işlemi tamamlandıktan sonra `TODO.md`'deki ilgili maddeyi işaretleyin ve
  tarih ile yöntemi not edin.

## Anonimleştirme seçeneği

Gelecekte pilot verisiyle istatistik çalışması gerekiyorsa doğrudan silme
yerine kişisel alanlar (ad soyad, e-posta, teslim kodu) anonimleştirilebilir;
ancak bu yöntem için ayrı bir hukuk/KVKK onayı ve teknik tasarım gerekir. Bu
dönem için varsayılan yöntem yukarıdaki tam silmedir.
