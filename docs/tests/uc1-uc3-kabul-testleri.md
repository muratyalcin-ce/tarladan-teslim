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

| Use-case | FR'ler | Durum |
| --- | --- | --- |
| UC1 Grup Oluştur | FR-4.2.1, FR-4.2.5 (kısmi: yalnız alt sınır), FR-4.2.8 (kısmi: yalnız geçerli değerler 5 ve 7), FR-4.2.10 (kısmi: yalnız geçerli 2 ve 3 gün), FR-4.2.11, FR-4.2.16, FR-4.2.17 (kısmi: Grup Yöneticisi görür, Tüketici görmez), FR-4.2.18, FR-4.2.19, FR-4.2.20, FR-4.2.21, FR-4.2.22 (kısmi: yalnız GET), FR-4.10.6 (kısmi: yalnız `/groups/new`, belirteçsiz POST → 403), FR-4.10.7 (kısmi: yalnız `/groups/new` CSRF'siz POST'ta grup oluşmaz) | Bu dosyada doğrulanır |
| UC1 Grup Oluştur | FR-4.2.24 | Bu dosyada değil; `tests/test_delivery_ready.py::test_window_change_applies_only_to_later_orders` ile doğrulanır |
| UC2 Gruba Katıl | FR-4.3.1, FR-4.3.2, FR-4.3.5, FR-4.3.6, FR-4.3.7 (sayfadaki rol seçenekleri), FR-4.3.9, FR-4.3.10, FR-4.3.11 (kısmi: veritabanı (user_id, group_id) benzersizlik kısıtı bu dosyada denetlenmez), FR-4.3.12, FR-4.3.13, FR-4.3.14 (kısmi: yalnız Üretici dalı), FR-4.3.18, FR-4.3.19, FR-4.3.20 | Bu dosyada ve `tests/test_groups_join.py`'de doğrulanır |
| UC3 Üretici Başvurusunu Onayla | FR-4.4.1 (kısmi: yalnız grup dışı kullanıcı), FR-4.4.3, FR-4.4.4, FR-4.4.5, FR-4.4.6, FR-4.4.7 (kısmi: yalnız reddedilmiş başvuruya onay), FR-4.4.11 | Bu dosyada ve `tests/test_group_applications.py`'de doğrulanır |
| UC3 Üretici Başvurusunu Onayla | FR-4.4.12–FR-4.4.13 | Bu dosyada değil; `tests/test_harvest_lists_create.py` ve `tests/test_group_applications.py` ile doğrulanır |

HTMX'e özgü FR-4.4.10 ve FR-4.4.11 ile ayrıntılı hata/CSRF/atomiklik
senaryoları mevcut `tests/test_group_applications.py`,
`tests/test_groups_create.py`, `tests/test_groups_join.py` ve
`tests/test_groups_detail_settings.py` dosyalarında kapsanmaktadır.

## Notlar

- Testler her aktör için ayrı `AsyncClient` ve oturum çerezi kullanır.
- CSRF belirteçleri ilgili formun `action` değerine göre alınır.
- Veritabanı doğrulamaları `populate_existing=True` ile tazelenir.
- `clean_database` fixture'ı testler arasında tabloları temizler.
