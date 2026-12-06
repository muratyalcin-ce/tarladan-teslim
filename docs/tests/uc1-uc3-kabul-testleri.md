# UC1–UC3 kabul testleri

Bu belge, UC1 Grup Oluştur, UC2 Gruba Katıl ve UC3 Üretici Başvurusunu Onayla
use-case'lerinin kabul testlerini FR numaralarına bağlar. Testler gerçek HTTP
uygulaması, oturum çerezleri, form CSRF belirteçleri ve PostgreSQL üzerinden
çalışır.

## Çalıştırma

```bash
make test ARGS="-k uc1_uc3_acceptance"
```

Tam paket:

```bash
make test
```

## Testler

| Test | Kapsam |
| --- | --- |
| `test_uc1_manager_creates_group_and_updates_settings` | Yönetici kaydı, grup oluşturma, ayrıntı sayfası, davet bağlantısı, ayar güncellemesi |
| `test_uc1_group_access_and_validation_rules` | Grup formu doğrulaması, CSRF, üye olmayan ve yönetici olmayan erişimi |
| `test_uc2_consumer_registers_from_invite_and_joins` | Davet sayfası, kayıt sonrası davet sayfasına dönüş, tüketicinin doğrudan aktif katılımı |
| `test_uc2_producer_applies_and_sees_pending_status` | Üreticinin onay bekleyen başvurusu, davet sayfasındaki durum, grup ayrıntısına erişememesi |
| `test_uc2_active_and_pending_members_cannot_join_twice` | Aktif üye ve bekleyen üretici için ikinci katılımın HTTP 409 ile reddi |
| `test_uc2_rejected_producer_can_reapply` | Reddedilen üreticinin aynı üyelik kaydını onay bekleyen duruma getirmesi |
| `test_uc3_manager_approves_producer_and_producer_gains_access` | Başvuru listesi, onay, üreticinin aktifleşmesi ve grup ayrıntısına erişimi |
| `test_uc3_reject_and_authorization_conflicts` | Red, işlenmiş başvuruda HTTP 409, yönetici olmayan erişimde HTTP 403 |
| `test_full_uc1_uc2_uc3_lifecycle` | Yönetici, tüketici ve üreticinin uçtan uca tam döngüsü |

## FR eşlemesi

| Use-case | FR aralığı | Durum |
| --- | --- | --- |
| UC1 Grup Oluştur | FR-4.2.1–FR-4.2.23 | Kabul testleri eklendi |
| UC1 Grup Oluştur | FR-4.2.24 | Ertelendi: sipariş modeli ve teslimata hazır işaretleme henüz yok |
| UC2 Gruba Katıl | FR-4.3.1–FR-4.3.20 | Kabul testleri eklendi |
| UC3 Üretici Başvurusunu Onayla | FR-4.4.1–FR-4.4.11 | Kabul testleri eklendi |
| UC3 Üretici Başvurusunu Onayla | FR-4.4.12–FR-4.4.13 | Ertelendi: üretici hasat listesi işlemleri UC4 ile gelecek |

HTMX'e özgü FR-4.4.10 ve FR-4.4.11 ile ayrıntılı hata/CSRF/atomiklik
senaryoları mevcut `tests/test_group_applications.py`,
`tests/test_groups_create.py`, `tests/test_groups_join.py` ve
`tests/test_groups_detail_settings.py` dosyalarında kapsanmaktadır.

## Notlar

- Testler her aktör için ayrı `AsyncClient` ve oturum çerezi kullanır.
- CSRF belirteçleri ilgili formun `action` değerine göre alınır.
- Veritabanı doğrulamaları `populate_existing=True` ile tazelenir.
- `clean_database` fixture'ı testler arasında tabloları temizler.
