# UC4–UC8 kabul testleri

Bu belge, UC4 Hasat Listesi Aç, UC5 Ön Sipariş Ver, UC6 Toplama Listesini
Oluştur, UC7 Teslim Listesini Oluştur ve UC8 Teslimi İşaretle use-case'lerinin
FR numaralarını test dosyalarına bağlar. Testler gerçek HTTP uygulaması, oturum
çerezleri, form CSRF belirteçleri ve PostgreSQL üzerinden çalışır.

## Çalıştırma

```bash
make test
```

Tek bir dosya:

```bash
make test ARGS="tests/test_orders_create.py"
```

## UC4 Hasat listesi aç

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.4.12–FR-4.4.13 | `test_harvest_lists_create.py`, `test_group_applications.py` | Onaylı üretici sonraki istekte yetkilidir; onay bekleyen/reddedilmiş üretici 403 alır. |
| FR-4.5.1–FR-4.5.9 | `test_harvest_lists_create.py` | Oluşturma sayfası, son sipariş zamanı, UTC saklama, doğrulama, taslak sahipliği ve yönlendirme. |
| FR-4.5.10–FR-4.5.18 | `test_harvest_lists_items.py` | Katalogdan ürün, fiyat/miktar doğrulaması, kalan miktar, tekrar eden ürün, sahiplik ve HTMX parçası. |
| FR-4.5.19–FR-4.5.22 | `test_harvest_lists_publish.py` | Yayınlama ön koşulları, sahiplik, yayında değişiklik reddi ve 409. |
| FR-4.5.23–FR-4.5.29 | `test_harvest_lists_visibility.py` | Açık/kapalı görünürlük, sipariş veren tüketici, liste sayfası ve boş ileti. |
| FR-4.5.30–FR-4.5.32 | `test_harvest_lists_manager_remove.py` | Yöneticinin siparişsiz kalemi kaldırması, siparişli kalemde 409 ve yetki. |

## UC5 Ön sipariş ver

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.6.1–FR-4.6.4 | `test_orders_create.py` | Yalnız aktif tüketici, bilinmeyen liste, kapalı liste ve sipariş bağlantısı. |
| FR-4.6.5–FR-4.6.10 | `test_orders_create.py`, `test_orders_total.py` | Form alanları, cayma onayı, miktar doğrulaması ve canlı toplam. |
| FR-4.6.11–FR-4.6.18 | `test_orders_create.py`, `test_orders_concurrency.py` | Stok sınırı, atomik sipariş, eşzamanlılık, sunucu toplamı, sipariş kalemi kopyası ve ödeme yönlendirmesi. |
| FR-4.6.19–FR-4.6.25 | `test_orders_payment.py` | Simüle ödeme, kart alanı yokluğu, sahiplik, 409 ve yönlendirme. |
| FR-4.6.26–FR-4.6.30 | `test_orders_list.py` | Siparişlerim, durum etiketleri, sıralama, ödeme bağlantısı ve boş ileti. |
| FR-4.6.31–FR-4.6.33 | `test_orders_cancel.py` | Okuma anında iptal, stok geri yazımı, atomiklik ve okunmadan değişiklik olmaması. |
| FR-4.10.12 | `test_content_filter.py` | Ad soyad, grup adı ve teslim noktasında telefon/IBAN/bağlantı reddi. |

## UC6 Toplama listesi

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.7.1–FR-4.7.2 | `test_collection.py` | Yalnız sahip üretici ve bilinmeyen liste 404. |
| FR-4.7.3–FR-4.7.7 | `test_collection.py` | Ödenmiş siparişler, ürün bazında toplam, katalog adı/birim ve siparişsiz kalemin dışlanması. |
| FR-4.7.8–FR-4.7.11 | `test_collection.py` | Salt okunur sayfa, her istekte yeniden hesaplama, boş ileti ve Türkçe sıralama. |

## UC7 Teslim listesi ve bildirim

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.8.1–FR-4.8.7 | `test_delivery.py` | Sahip üretici, ödenmiş siparişler, satır içeriği, düğme görünürlüğü ve boş ileti. |
| FR-4.8.8–FR-4.8.15 | `test_delivery_ready.py` | Ödenmemiş sipariş 409, teslimata hazır işaretleme, 6 haneli kod, çakışma, tek kod ve alma süresi. |
| FR-4.8.16–FR-4.8.21 | `test_delivery_ready.py`, `test_notifications.py` | Bildirim kaydı, kodu yalnız sahibine gösterme, atomiklik, ikinci işaretleme 409 ve HTMX satırı. |
| FR-4.8.22–FR-4.8.26 | `test_notifications.py` | Üst çubuk sayacı, kendi bildirimleri, okundu işareti, sayaç düşümü ve boş ileti. |
| FR-4.2.24 | `test_delivery_ready.py` | Alma süresi değişikliğinin yalnız sonraki siparişlere uygulanması. |
| FR-4.10.14 | `test_delivery_ready.py` | Aktif kod benzersizliği ve kullanılmış kodun yeniden üretilebilmesi. |
| NFR-5.2.2, NFR-5.2.6 | `test_delivery_ready.py`, `test_notifications.py` | Sayfaların önbelleğe alınmaması ve kodun günlüğe yazılmaması. |

FR-4.8.18 (kodun e-posta/SMS/dış çağrıyla gönderilmemesi) otomatik testle
değil, kod incelemesiyle doğrulanır: teslim kodu yalnızca veritabanındaki
bildirim kaydında ve sahibinin sayfasında bulunur; dış gönderim yolu yoktur.
İlgili testler `test_delivery_ready.py` ve `test_notifications.py` içindeki
`test_only_hash_stored_and_code_in_owner_notification`, `test_code_not_logged`
ve `test_code_not_shown_to_producer_or_manager` testleridir.

## UC8 Teslimi işaretle

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.9.1–FR-4.9.9 | `test_pickup.py` | Oturum, yalnız kod alanı, biçim hatası, sahiplik, başarılı teslim ve HTMX sonucu. |
| FR-4.9.10–FR-4.9.18 | `test_pickup.py`, `test_pickup_lock.py` | Atomiklik, genel ret, sayaç, beş hatada 15 dakika kilit, kullanıcıya özel kilit, tek kullanım ve eşzamanlılık. |
| FR-4.9.19–FR-4.9.24 | `test_pickup.py`, `test_pickup_deadline.py` | Süre sınırı, kodun bildirimden silinmesi, "Alınmadı", okuma anında hesaplama, hatırlatma ve teslim listesi. |
| FR-4.9.25–FR-4.9.28 | `test_uncollected.py` | Yönetici sayfası, satır içeriği, yetki ve boş ileti. |
| NFR-5.2.2, NFR-5.2.6 | `test_pickup.py`, `test_uncollected.py` | Önbelleğe almama ve kodun günlüğe yazılmaması. |

FR-4.9.22 için `test_pickup_deadline.py` içindeki
`test_not_picked_up_is_computed_on_read_without_status_write` testi, "Alınmadı"
etiketinin okuma anında hesaplandığını ve sipariş durumunun veritabanına
yazılmadığını doğrular.

## UC2 ve UC3 düzeltmeleri

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.3.6, FR-4.1.25–FR-4.1.26 | `test_groups_join.py` | Davet sayfasından giriş/kayıt sonrası davete dönüş ve güvenli `next` doğrulaması. |
| FR-4.4.3 | `test_group_applications.py` | Kararın başvuru zamanını değiştirmemesi ve yeniden başvuruda yeni zaman. |
| FR-4.4.7, FR-4.4.10–FR-4.4.11 | `test_group_applications.py` | İkinci karar 409, HTMX satırı ve başvuru zamanı. |
| FR-4.3.14 | `test_groups_join.py` | Reddedilen üyenin aynı üyelik kaydıyla yeniden katılması. |

## Uçtan uca UC4–UC5

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.5.19–FR-4.5.20, FR-4.6.1–FR-4.6.25 | `test_uc4_uc5_acceptance.py` | Üretici listeyi yayınlar; tüketici 2 kg sipariş verip öder; toplam 50,00 TL, sipariş ödendi ve kalan stok 8 kg. |

## Uçtan uca UC6–UC8

| FR | Test dosyası | Kapsam |
| --- | --- | --- |
| FR-4.7.3–FR-4.7.11, FR-4.8.8–FR-4.8.26, FR-4.9.4–FR-4.9.9 | `test_uc6_uc8_acceptance.py` | Toplama listesi sipariş toplamıyla eşleşir; üretici teslimata hazır işaretler; teslim kodu yalnızca tüketicinin bildiriminde görünür; tüketici kodu girince sipariş teslim edildi olur ve kod bildirimden silinir. |

## Notlar

- Uçtan uca UC4–UC5 kabul testi `test_uc4_uc5_acceptance.py` ile eklendi.
- Uçtan uca UC6–UC8 kabul testi `test_uc6_uc8_acceptance.py` ile eklendi.
- Testler her aktör için ayrı `AsyncClient` ve oturum çerezi kullanır.
- CSRF belirteçleri ilgili formun `action` değerine göre alınır.
