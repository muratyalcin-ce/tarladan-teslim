# Yapılacaklar - Tarladan Teslim

Kaynak: Fizibilite Raporu, Tablo 2, 15, 19, 21, 28. Kurallar ve kapsam: PROJECT.md
- Her madde yaklaşık tek oturumluk iştir (1-2 saat). Büyük gelirse böl.
- Etiketler: [FE] Tuna - [BE] Yunus - [DB/Test] Eren - [ALT] Murat - [PM] Tuna - [Ekip] hepsi
- GitHub Projects ile ilişki: Ana liste bu dosyada yer alır, Github Projects ile takibi yapılır.
- Yeni belirsizlik çıkarsa [netleştir] etiketiyle eklenir.

## Takvim (ders haftaları)
| Hafta | Tarih | Odak | Teslim |
| --- | --- | --- | --- |
| H10 | 23-27 Kas | Faz 0 iskelet, Faz 1 başlangıç | M2 İsterler Raporu (H10-H11) |
| H11 | 30 Kas-4 Ara | Faz 1, Faz 2 | M2 |
| H12 | 7-11 Ara | Faz 2, Faz 3 | — |
| H13 | 14-18 Ara | Faz 3, Faz 4 başlangıç | M3 TEYDEB öneri dosyası |
| H14 | 21-25 Ara | Pilot 1. hafta, düzeltmeler | M4 Sunum ve final (H14-H15) |
| H15 | 28 Ara-1 Oca | Pilot 2. hafta, ölçüm | M4 |

## Faz 0 - İskelet ve ortak kurallar (H10)
- [x] [ALT] Depo iskeleti: klasör yapısı, uv projesi, kilitli bağımlılıklar, .gitignore, .env.example
- [x] [ALT] docker-compose: uygulama + PostgreSQL + nginx yerelde tek komutla açılır
- [x] [ALT] Alembic baseline, migration akışı ve tek seferlik `migrate` servisi
- [x] [ALT] FastAPI iskeleti: Jinja2, statik dosyalar, htmx (vendored), /healthz ve /readyz
- [x] [ALT] pytest'i bağımlılıklara ekle + GitHub Actions: her PR'da lint, migration ve test
- [-] [ALT] GitHub'da main dal koruması ve en az bir inceleme kuralını etkinleştir (Abonelik gerekli, yapılmayacak.)
- [x] [Ekip] Herkes iskeleti kendi bilgisayarında README'deki adımlarla çalıştırabiliyor
- [x] [FE] base.html: mobil uyumlu düzen, üst menü, bilgi/hata mesajı alanı (mevcut şablonları temel al)
- [x] [FE] HTMX öğrenme: mevcut /hello örneğini incele, bir form + listeyi sayfa yenilemeden güncelleyen küçük deneme (Risk R1)
- [x] [DB/Test] Veritabanı şeması taslağı (ER diyagramı) - İP4
- [x] [BE+FE] Her ekran hangi URL'den hangi veriyi almalıdır. PROJECT.md dosyasında belirtilmelidir.
- [x] [Ekip] Kararlar: kod içi adlandırma dili (iskelet İngilizce), biçimlendirici -> PROJECT.md

## Faz 1 - Kimlik ve grup: UC1-UC3 (H10-H11)
- [x] [DB/Test] Modeller: Kullanıcı, Grup (teslim noktası, teslim günleri, alma süresi), Üyelik (rol, durum)
- [x] [BE] Giriş/çıkış: Argon2 doğrulama, 30 günlük oturum, CSRF, hatalı giriş sınırı
- [x] [BE] Kayıt: parola özeti, KVKK onayı, e-posta tekilliği
- [x] [BE] Rol ve üyelik denetimi (her istekte) + yetki testleri
- [x] [BE] FR-4.1.26 giriş sonrası geri dönüş adresi (/login?next=...); yalnızca / ile başlayan iç yollar kabul edilir
- [x] [FE] Kayıt ve giriş ekranları
- [x] [FE] KVKK aydınlatma sayfası + kayıt formunda bağlantısı
- [x] [BE] UC1 Grup Oluştur: teslim noktası, haftalık 2-3 teslim günü, alma süresi (en çok 7 gün)
- [x] [FE] UC1 Grup oluşturma ve grup ayarları ekranı (#25, #26)
- [x] [BE] UC2 Gruba Katıl: davet bağlantısıyla katılma, tüketici doğrudan üye olur, üretici "onay bekliyor" durumunda başlar (K-006) (#21)
- [x] [FE] UC2 Katılma ekranı (rol seçimi: üretici / tüketici) (#27)
- [x] [BE] UC3 Üretici başvurusunu onayla / reddet (#22)
- [x] [FE] UC3 Yönetici için başvuru listesi ekranı (#30)
- [x] [DB/Test] UC1-UC3 kabul testleri (#28)
- [x] [BE] 4.10 hata yanıtları: FR-4.10.4 var olmayan grup 404 (require_active_member önce grup varlığını denetler; 403 sabitleyen test güncellenir), FR-4.10.3/4 Türkçe iletiler + exception handler + Türkçe 403/404 şablonları, FR-4.10.20 HTMX ağ hatasında 'Bağlantı kurulamadı', FR-4.10.22 veritabanı hatasında 503, HTMX'te 403/404/422/500 swap, application_row CSRF/404 dalında satır id'si kaybı (#24)

## Faz 2 - Haftalık sipariş döngüsü: UC4-UC5 (H11-H12)
- [x] [DB/Test] Ürün kataloğu (önceden tanımlı ürün ve birimler) + örnek veri
- [x] [DB/Test] Modeller: Hasat listesi, liste kalemi (ürün, birim, fiyat, miktar), Sipariş, sipariş kalemi, ödeme durumu
- [x] [BE] UC4 Hasat Listesi Aç: katalogdan seçim, birim ve fiyat zorunlu, üretici son sipariş tarihini girer (K-007)
- [x] [BE] Üretici yetki fonksiyonu (require_active_producer benzeri, FR-4.5.1) + FR-4.4.12/13 hasat listesi sayfası testi — UC4 ile
- [x] [BE] Son sipariş tarihi geçince yeni sipariş kapanı ve; liste yalnızca sipariş verenlere görünür (K-007)
- [x] [BE] İçerik denetimi: telefon, IBAN, bağlantı içeren metinleri engelleme + birim testleri (grup adı ve teslim noktası dahil, UC1 A2)
- [x] [FE] UC4 Hasat listesi oluşturma ekranı (HTMX ile kalem ekleme/silme)
- [x] [BE] UC5 Ön Sipariş Ver: miktar kalan stoğu aşamaz, stok düşümü işlem bütünlüğüyle
- [x] [FE] UC5 Hasat listesini görüntüleme ve sipariş ekranı
- [x] [FE] Sipariş öncesi "cayma hakkı yoktur" bilgisi + onay kutusu
- [x] [BE] Simüle ödeme adımı (yalnızca ödeme durumu kaydı)
- [x] [FE] Simüle ödeme ekranı: "Bu bir simülasyondur", kart alanı yok
- [x] [FE] "Siparişlerim" ekranı: sipariş durumları
- [x] [BE] Hasat listesi yayınlama (taslak/yayında durumu)
- [x] [BE] Grup Yöneticisi hasat listesi kalemini kaldırır
- [x] [BE] Ödenmemiş siparişi iptal et ve stoğu geri yaz
- [x] [DB/Test] Eşzamanlı sipariş ve stok testi (`test_orders_concurrency.py`)
- [x] [DB/Test] UC4-UC5 uçtan uca kabul testi (`test_uc4_uc5_acceptance.py`)

## Faz 3 - Toplama ve teslim: UC6-UC8 (H12-H13)
- [x] [BE] UC6 Toplama Listesi: siparişlerden ürün bazında toplam miktar
- [x] [FE] UC6 Toplama listesi ekranı (telefonda okunur)
- [x] [BE] UC7 Teslim Listesi: sipariş bazında liste, "teslim noktasına bırakıldı" işareti, teslim kodu üretimi
- [x] [FE] UC7 Teslim listesi ekranı
- [x] [BE] Uygulama içi bildirimler: ürün teslim noktasında + kod gösterimi
- [x] [FE] Bildirim alanı (menüde sayaç ve liste)
- [x] [BE] UC8 Teslimi İşaretle: kod doğrulama, tek kullanım, süre kontrolü, hatalı deneme sınırı
- [x] [FE] Teslim noktası ekranı: kod girişi + simüle "bölme açıldı" mesajı (bölme numarası gösterilmez)
- [x] [BE] Alma süresi kuralları: bitimden 1 gün önce hatırlatma, süre dolunca "Alınmadı", kontrol sayfa açılışında yapılır (K-009)
- [x] [FE] Üretici ve yönetici için "Alınmadı" siparişler görünümü
- [x] [DB/Test] Teslim kodu ve alma süresi testleri, liste miktarı = sipariş toplamı testi
- [x] [DB/Test] UC6-UC8 uçtan uca kabul testi (kabul testi PR'ında)
- [x] [TEST] FR-4.2.24: hazır işaretlemeden önce/sonra alma süresi testi (sipariş modeli gelince)

## Faz 4 - Kalite, dağıtım, pilot (H13-H15)
- [x] [FE] Uygulama içi kullanım kılavuzu (üretici, tüketici, yönetici)
- [ ] [FE] Erişilebilirlik kontrolü: WCAG 2.2 AA (karşıtlık, klavye, etiketli alanlar)
- [ ] [FE] Mobil sayfa yükleme ölçümü: hasat listesi ve sipariş sayfaları 3 saniyenin altında (5 ölçüm ortalaması)
- [x] [ALT] Güvenlik kontrol listesi (Fizibilite Tablo 15, OWASP Top 10:2025)
- [x] [ALT] Oracle Cloud sunucu kurulumu, Docker ile yayın, oracle.myalcyn.dev + Let's Encrypt HTTPS
- [ ] [ALT] Günlük veritabanı yedeği (sunucu dışında)
- [x] [DB/Test] Demo verisi: 1 üretici, 3 tüketici, 1 yönetici, örnek hasat listesi
- [ ] [DB/Test] 8 use-case'in 8'i kabul testlerinden geçer (başarı ölçütü)
- [ ] [PM] Pilot hazırlığı: gönüllüler, kısa tanıtım, teslim günlerinin duyurusu
- [ ] [Ekip] Pilot: 21-31 Aralık, en az 2 tam haftalık döngü, Teslimi İşaretle kayıtları + gözlem notu
- [ ] [FE] Pilot sonu memnuniyet anketi (3 soru: kolaylık, güven, tekrar kullanma, hedef 4/5)
- [ ] [PM] Pilot verisinin 30 gün içinde silinmesi ya da anonimleştirilmesi (KVKK)

## Raporlar ve teslimler (kod dışı)
- [x] [DB/Test] İsterler Raporu (IEEE 830) + use-case tanımları - M2, H10-H11
- [x] [DB/Test] UML modelleri (Enterprise Architect) - İP4, H9-H11
- [ ] [ALT] TEYDEB proje öneri dosyası - M3, H13
- [ ] [PM] Sunum, demo ve final raporu - M4, H14-H15
