# Tarladan Teslim - Proje Spesifikasyonu

Bu dosya bu depoda çalışan tüm ekip üyeleri ve AI araçları içindir. Kod yazmadan önce oku.
Kaynak: Fizibilite Raporu (18 Kasım 2026). Yapılacaklar [TODO.md](TODO.md) dosyasındadır, tanıtım ve kurulum ise [README.md](README.md) dosyasında yer alır.

## Amaç
Küçük üreticilerin ürünlerini yakın çevrelerindeki tüketicilere haftalık ön sipariş düzeniyle
aracısız satabilmesi için kural tabanlı, mobil uyumlu bir web uygulaması (REKO modelinden esinlenir).
Üretici hasat listesini açar, tüketici ön sipariş verir, üretici siparişleri teslim noktasındaki
dolaplara bırakır, tüketici ürünü siparişe özel teslim koduyla alır.
BMT-315 Yazılım Mühendisliği dönem projesi, Şube-2, 4 kişilik ekip.

## Aktörler
- Üretici: hasat listesi açar, toplama ve teslim listelerini oluşturur.
- Tüketici: gruba katılır, ön sipariş verir, teslim noktasında kodla teslimi işaretler.
- Grup Yöneticisi: grubu kurar, üretici başvurularını onaylar, grup ayarlarını yönetir.

## Use-case'ler (8 adet, küme değişmez)
| No | Use-case | Aktör |
| --- | --- | --- |
| UC1 | Grup Oluştur | Grup Yöneticisi |
| UC2 | Gruba Katıl | Üretici, Tüketici |
| UC3 | Üretici Başvurusunu Onayla | Grup Yöneticisi |
| UC4 | Hasat Listesi Aç | Üretici |
| UC5 | Ön Sipariş Ver | Tüketici |
| UC6 | Toplama Listesini Oluştur | Üretici |
| UC7 | Teslim Listesini Oluştur | Üretici |
| UC8 | Teslimi İşaretle | Tüketici |
Bildirim ve simüle ödeme ayrı use-case değildir; sistemin iç adımlarıdır.

## İş kuralları
- Kullanıcılar gruba davet bağlantısıyla katılır. Tüketici bağlantıyla doğrudan katılır (onay yok);
  üretici başvurusu Grup Yöneticisi onayına tabidir.
- Üretici hasat listesini açarken son sipariş tarihini ve saatini kendisi belirler. Bu an geçince
  yeni sipariş alınmaz ve liste yalnızca o listeden sipariş vermiş tüketicilere görünür.
- Giriş yapınca oturum çerezi saklanır; kullanıcı 30 gün boyunca tekrar giriş yapmadan devam eder,
  süre dolunca yeniden giriş ister.
- Ürün katalogdan seçilir; birim ve fiyat zorunludur.
- Telefon numarası, IBAN ve bağlantı (URL) içeren metinler kural tabanlı olarak engellenir.
- Toplama ve teslim listeleri siparişlerden kural tabanlı derlenir; listelerdeki miktarlar siparişlerle birebir tutmalıdır.
- Teslim günü haftada 2-3 gündür. Üretici siparişleri teslim noktasındaki dolap bölmelerine bırakır.
- Ürün teslim noktasına bırakılınca tüketiciye uygulama içinde bildirim ve teslim kodu gösterilir.
- Teslim kodu: rastgele, tahmin edilemez, siparişe özel, tek kullanımlık. Teslimden ya da alma süresi
  bitince geçersiz olur. Art arda hatalı kod denemesi sınırlanır.
- Alma süresi en çok 7 gündür (grup ayarı; varsayılan 7 gün). Süre dolmadan 1 gün önce tüketiciye
  hatırlatma gösterilir. Süre dolunca sipariş "Alınmadı" olur ve Üretici ile Grup Yöneticisinin listesinde görünür.
  Bu kontrol arka plan işiyle değil, sipariş görüntülenirken tarih karşılaştırılarak yapılır.
- Çabuk bozulan gıda olduğu için cayma hakkı yoktur. Bu bilgi sipariş öncesinde gösterilir ve tüketici onaylar.
- Ödeme adımı simüle edilir: kart bilgisi alınmaz, işlenmez, saklanmaz. Siparişte yalnızca ödeme durumu tutulur.
- Teslim noktası ekranı: kod girilir, doğrulanırsa simüle "bölme açıldı" mesajı gösterilir. Bölme numarası tüketiciye gösterilmez.
- Soğuk zincir gerektiren ürünler satılmaz.

## Kapsam DIŞI, sorulmadan EKLENMEZ
- Pazaryeri işlevleri: herkese açık vitrin, komisyon, satıcı puanlama
- Gerçek ödeme tahsilatı ve ödeme sağlayıcı entegrasyonu
- Kargo, evde teslim, motokurye (ileride değerlendirilebilir)
- Akıllı dolap: kilit, mini PC, donanım yazılımı (demoda simüle)
- Gerçek pilot: gerçek ürün/para alışverişi (pilot gönüllü öğrencilerle simülasyon)
- E-posta, SMS, harita, kargo API'si gibi dış sistemler (yalnızca Let's Encrypt kullanılır)
- Soğuk zincir: depolama ve sıcaklık izleme
- Üründe yapay zekâ özelliği (AI yalnızca geliştirmede yardımcı araç)
- Yerel mobil uygulama
- Ürün ve üretici denetimi (gıda güvenliği/kalite). Grup Yöneticisinin uygunsuz kalemi kaldırması (K-020, K-030) bu kapsamda değildir.

## Teknoloji (sürümler sabitlenir)
Python 3.13.18 + uv 0.13.6, FastAPI 0.162.0 (Starlette 1.10.0), Uvicorn 0.54.0, Jinja2 3.1.6,
HTMX 2.0.11, PostgreSQL 18.6, SQLAlchemy 2.1.6, psycopg 3.3.6, Alembic 1.20.1, pytest 9.2.0,
nginx 1.30.6, Docker Engine 29, Oracle Cloud Arm (Always Free), oracle.myalcyn.dev alan adı + Let's Encrypt.
- Sunucu tarafı şablon (Jinja2 + HTMX). Ayrı JS framework'ü (React, Vue) ve JS derleme zinciri yok.
- HTMX sorun çıkarırsa düz form gönderimine dönülebilir (Risk R1).
- Yeni kütüphane eklemek ekip kararıdır: önce sor, onaylanırsa "Kararlar"a yaz.

## Güvenlik ve KVKK (Fizibilite Tablo 13, 15)
- Rol ve grup üyeliği her istekte denetlenir. Üretici yalnızca kendi listesini, tüketici yalnızca kendi siparişini yönetir. Yetki testleri yazılır.
- Parola yalnızca tuzlu ve yavaş özetle saklanır. Oturum zaman aşımı ve art arda hatalı giriş sınırı vardır.
- Sorgular parametrelidir (ORM), şablonlarda otomatik kaçış açıktır.
- Gizli anahtarlar ortam değişkenindedir (.env), kesinlikle depoya girmez. Bağımlılık sürümleri sabitlenir.
- Günlüklerde parola ve gereksiz kişisel veri tutulmaz.
- Toplanan veri: ad-soyad, e-posta (giriş kimliği), parola özeti, grup üyeliği, sipariş kayıtları, teknik kayıtlar. Fazlası toplanmaz.
- Kayıt sırasında ve ayrı bir sayfada KVKK aydınlatma metni gösterilir.
- Erişilebilirlik hedefi WCAG 2.2 AA: renk karşıtlığı, klavyeyle gezinme, etiketli form alanları.

## Ekip ve roller
- Recep Tuna Göldal: proje yöneticisi, frontend (Jinja2/HTMX ekranları, mobil uyum, erişilebilirlik, uygulama içi kılavuz)
- Yunus Berke Bakır: backend (FastAPI, iş kuralları, kimlik/rol, teslim kodu, simüle ödeme, içerik denetimi)
- Eren Karaduman: veritabanı ve test (PostgreSQL şeması, isterler raporu, birim ve kabul testleri)
- Murat Yalçın: altyapı ve dağıtım (Docker, sunucu, güvenlik kontrol listesi, yedekleme, TEYDEB dosyası)

## Çalışma düzeni
- Herkes kendi dalında çalışır. main branşı korunur, birleştirmeden önce en az bir üye PR'ı inceler, main branşına Murat birleştirir.
- Her birleştirmede GitHub Actions ile pytest çalışır, başarısız derleme olur ise branş main branşla birleştirilmez.
- Görev takibi için GitHub Projects kullanılacaktır, plan ise [TODO.md'de](TODO.md) yer alır.

## Klasör yapısı (Basit proje hiyerarşisi)
```
app/
  config.py      ortam değişkenlerinden ayarlar
  db.py          async veritabanı motoru ve oturumlar
  main.py        uygulama kurulumu, router kaydı ve temel rotalar
  templating.py  Jinja2 ortak render yardımcısı
  session.py     oturum çerezi ara katmanı ve oturumdaki kullanıcı
  csrf.py        CSRF belirteci üretme ve doğrulama
  security.py    Argon2 parola özeti, e-posta normalizasyonu, parola kuralları
  routers/       sayfa rotaları (auth, groups, legal)
  services/      iş kuralları (auth: kayıt ve giriş)
  models/        SQLAlchemy modelleri (tablolar artımlarla eklenir)
  templates/     Jinja2 şablonları
  static/        CSS, logo, küçük JS (parola göster) ve depoya gömülü (vendored) htmx
migrations/      Alembic migration zinciri
scripts/         test.sh, migrate.sh, revision.sh yardımcı betikleri
tests/           pytest testleri
nginx/           ters proxy imajı ve ayarı
alembic.ini      Alembic yapılandırması
Dockerfile, docker-compose.yml   app + nginx + postgres + migrate
.env.example     ortam şablonu (.env gitignore'da)
pyproject.toml, uv.lock          bağımlılıklar ve kilitli sürümler
```
- Veritabanı erişimi async SQLAlchemy + psycopg ile. Yeni kod bu düzene uyar.
- Alembic zinciri 0001 baseline ile başlar; tablolar artımlarla eklenir. Güncel head için: `uv run alembic heads`
- htmx depoda (app/static) duruyor. CDN bağlantısı eklenmez.
- Mevcut sayfa uç noktaları aşağıdaki “Sayfa–endpoint sözleşmesi” tablosunda listelenmiştir; operasyonel uçlar `/healthz`, `/readyz`, `/nginx-health`, htmx örneği ise `/hello` yolundadır.
- Test ve migration komutları README.md'dedir.

## Veri modeli (taslak)

Ayrıntılı çizim: [genel bakış](docs/diagrams/er-diagram-overview.svg) · [ayrıntılı](docs/diagrams/er-diagram-detailed.svg)

Bu taslak her artımda migration ile güncellenir. Ayrıntılı kurallar için bu dosyanın "İş kuralları" bölümü geçerlidir.

```mermaid
erDiagram
    users ||--o{ memberships : has
    groups ||--o{ memberships : has
    groups ||--o{ group_pickup_days : schedules
    groups ||--o{ harvest_lists : contains
    users ||--o{ groups : creates
    memberships ||--o{ harvest_lists : produces
    harvest_lists ||--o{ harvest_list_items : contains
    catalog_products ||--o{ harvest_list_items : selected_as
    harvest_lists ||--o{ orders : receives
    memberships ||--o{ orders : places
    orders ||--o{ order_items : contains
    harvest_list_items ||--o{ order_items : ordered_as
    orders ||--o| delivery_codes : has
    users ||--o{ notifications : receives
```

| Tablo | Önemli alanlar / kurallar |
| --- | --- |
| `users` | normalize edilmiş benzersiz e-posta, Argon2 parola özeti, görünen ad, KVKK kabul zamanı, hatalı giriş sayacı/kilidi; teslim kodu hatalı deneme sayacı ve kilit zamanı (giriş sayacından ayrı alanlar, K-027) |
| `groups` | ad, teslim noktası, alma süresi (≤7 gün), benzersiz davet kodu, oluşturan kullanıcı |
| `group_pickup_days` | grup başına 2–3 haftalık teslim günü, `(group_id, weekday)` benzersiz |
| `memberships` | `(user_id, group_id)` benzersiz; rol `manager/producer/consumer`, durum `active/pending/rejected` |
| `catalog_products` | önceden tanımlı ürün adı ve birim; aktiflik; kullanıcı ürün eklemez |
| `harvest_lists` | grup, üretici üyeliği, son sipariş zamanı, durum (taslak/yayında, K-025) |
| `harvest_list_items` | ürün, birim, fiyat `Numeric(10,2)`, kalan miktar; `(liste, ürün)` benzersiz; üreticinin girdiği miktar 1–100.000 arası tam sayı; kalan miktar satıldıkça 0'a inebilir (K-032) |
| `orders` | tüketici üyeliği, hasat listesi, durum (`cancelled` = iptal edildi, K-028), simüle ödeme durumu, toplam, teslim zamanları |
| `order_items` | miktar, birim, birim fiyat, satır toplamı; ürün adı/birim/fiyat sipariş anında kopyalanır |
| `delivery_codes` | sipariş başına benzersiz, 64 karakterlik kod özeti, son kullanma, kullanım zamanı; hatalı deneme sayacı ve kilidi `users` alanlarındadır (K-027) |
| `notifications` | kullanıcı, `order_id`, geçerli olduğu sürece düz `delivery_code`, oluşturulma ve okunma zamanı; yalnızca uygulama içi |

Veritabanı değerleri (K-033): rol `manager` = Grup Yöneticisi, `producer` = Üretici, `consumer` = Tüketici; üyelik durumu `active` = aktif, `pending` = onay bekliyor, `rejected` = reddedildi; sipariş durumu `cancelled` = iptal edildi.

Kurallar:
- Para için `Numeric(10,2)`, zaman için `TIMESTAMPTZ` (UTC) kullanılır.
- Rol ve durumlar `VARCHAR + CHECK` ile tutulur; PostgreSQL native enum kullanılmaz.
- Sipariş oluşturma tek işlemde stok kontrolü yapar; eşzamanlı aşırı satış engellenir.
- Teslim kodu delivery_codes'ta yalnızca tek yönlü özet olarak saklanır; geçerli olduğu sürece bildirim kaydında düz metin durur, kullanılınca ya da süresi dolunca silinir (K-029). Kod tek kullanımlıktır ve deneme sınırı vardır.
- "Alınmadı" ve hatırlatma durumu arka plan işiyle değil, sayfa okunurken hesaplanır (K-009).
- Pilot verisi KVKK gereği 30 gün içinde silinir veya anonimleştirilir.

## Sayfa–endpoint sözleşmesi

Arayüz metinleri Türkçe, kod ve URL yolları İngilizcedir. Aşağıdaki tablo uygulanan yolları, şablonları ve yetki kurallarını gösterir.

| Metot | Yol | Rol | Şablon / parça | Not |
| --- | --- | --- | --- | --- |
| GET | `/` | herkes | `index.html` | Açılış sayfası |
| GET/POST | `/register` | herkes | `auth/register.html` | Kayıt + KVKK bağlantısı |
| GET/POST | `/login` | herkes | `auth/login.html` | 30 günlük oturum |
| POST | `/logout` | oturumlu | — | Çerezi temizler |
| GET | `/kvkk` | herkes | `legal/kvkk.html` | Aydınlatma metni |
| GET | `/guide` | herkes | `guide.html` | Uygulama içi kullanım kılavuzu |
| GET/POST | `/groups/new` | oturumlu | `groups/new.html` | UC1 |
| GET | `/groups` | oturumlu | `groups/list.html` | Kullanıcının aktif grupları |
| GET | `/groups/{group_id}` | üye | `groups/detail.html` | Grup ana sayfası |
| GET/POST | `/groups/{group_id}/settings` | Grup Yöneticisi | `groups/settings.html` | Teslim günleri, süre |
| GET | `/join/{invite_code}` | herkes | `groups/join.html` | Girişe yönlendirebilir; onay bekleyen üyelik durumu da burada gösterilir (K-042) |
| POST | `/join/{invite_code}` | oturumlu | `groups/join.html` | UC2 rol seçimi |
| GET | `/groups/{group_id}/applications` | Grup Yöneticisi | `groups/applications.html` | UC3 |
| POST | `/groups/{group_id}/applications/{membership_id}/approve` | Grup Yöneticisi | `partials/application_row.html` | UC3 |
| POST | `/groups/{group_id}/applications/{membership_id}/reject` | Grup Yöneticisi | `partials/application_row.html` | UC3 |
| GET | `/groups/{group_id}/harvest-lists` | üye | `harvest_lists/list.html` | UC4 listesi |
| GET/POST | `/groups/{group_id}/harvest-lists/new` | Üretici | `harvest_lists/new.html` | UC4 |
| GET | `/groups/{group_id}/uncollected` | Grup Yöneticisi | `groups/uncollected.html` | Alınmayan Siparişler (FR-4.9.25) |
| POST | `/harvest-lists/{list_id}/items` | Üretici (sahip) | `partials/harvest_items.html` | htmx kalem ekleme (yalnızca taslak, K-025) |
| POST | `/harvest-lists/{list_id}/items/{item_id}/delete` | Üretici (sahip) | `partials/harvest_items.html` | htmx kalem silme (yalnızca taslak, K-025) |
| POST | `/harvest-lists/{list_id}/deadline` | Üretici (sahip) | `harvest_lists/detail.html` | Taslakta son sipariş zamanını güncelle (FR-4.5.9) |
| POST | `/harvest-lists/{list_id}/publish` | Üretici (sahip) | `harvest_lists/detail.html` | Listeyi yayınla (K-025) |
| POST | `/harvest-lists/{list_id}/items/{item_id}/remove` | Grup Yöneticisi | `harvest_lists/detail.html` | Siparişsiz kalemi kaldır; siparişli kalemde 409 (K-020, K-030) |
| GET | `/harvest-lists/{list_id}` | grup üyesi / sipariş veren | `harvest_lists/detail.html` | K-007 görünürlük |
| GET/POST | `/harvest-lists/{list_id}/order` | Tüketici | `orders/new.html` | UC5 |
| GET | `/harvest-lists/{list_id}/order/total` | Tüketici | `partials/order_total.html` | Canlı toplam, sayfa yenilenmeden (FR-4.6.6) |
| GET | `/orders/{order_id}/payment` | Tüketici (sahip) | `orders/payment.html` | Simüle ödeme ekranı (K-024) |
| POST | `/orders/{order_id}/payment` | Tüketici (sahip) | `orders/payment.html` | Simüle ödeme |
| GET | `/orders` | Tüketici | `orders/list.html` | Kendi siparişleri |
| GET | `/harvest-lists/{list_id}/collection` | Üretici (sahip) | `harvest_lists/collection.html` | UC6 |
| GET | `/harvest-lists/{list_id}/delivery` | Üretici (sahip) | `harvest_lists/delivery.html` | UC7 |
| POST | `/orders/{order_id}/ready` | Üretici (sahip) | `partials/delivery_row.html` | Teslim kodunu üretir |
| GET | `/pickup` | oturumlu | `pickup/index.html` | Teslim noktası ekranı |
| POST | `/pickup/verify` | oturumlu | `partials/pickup_result.html` | UC8; simüle bölme |
| GET | `/notifications` | oturumlu | `notifications/index.html` | Uygulama içi |
| POST | `/notifications/{id}/read` | oturumlu | — | Okundu işaretle |

Her form POST'u CSRF korumalıdır; htmx parçaları yalnızca yetkili kullanıcıya döner. Yetkisiz erişimde 403 veya güvenli yönlendirme kullanılır. Kesin hata/başarı yönlendirmeleri ilgili artımın kabul testlerinde netleştirilir.

## Komutlar
- Yerelde çalıştır (uv): `docker compose up -d db` → `uv sync` → `uv run uvicorn app.main:app --reload` → http://127.0.0.1:8000
  (uv ile çalıştırırken .env'deki DATABASE_URL'de `db:5432` yerine `127.0.0.1:5433` kullanılır; Windows'ta `localhost` önce `::1`'e gider, Docker portu ise yalnızca 127.0.0.1'de açıktır)
- Docker ile çalıştır: `docker compose up --build` → http://127.0.0.1:8080
- Migration: `uv run alembic upgrade head`, yeni migration: `uv run alembic revision --autogenerate -m "..."`
- Ürün kataloğu örnek verisi: `make seed` 
- Test: `uv run pytest` (test veritabanı ve migration uygulanmış olmalı)
- Biçimlendir: `uv run ruff format .`, kontrol: `uv run ruff check .`

## Kod kuralları
- Arayüz metinleri Türkçe. Uygulamada "halka" değil "grup" kelimesi kullanılır.
- Kod tanımlayıcıları ve URL yolları İngilizce (K-011).
- [Aynı hata iki kez yapılınca buraya kural ekle]

## AI araçları için çalışma kuralları
- Kapsam dışı listesindeki hiçbir şeyi ekleme. Gerekli görürsen dur ve sor.
- İstenen görev dışındaki dosyaları değiştirme.
- İş kuralları ya da kararlarla çelişen bir istek gelirse uygulamadan önce çelişkiyi söyle.

## Kararlar (yeni karar EN ÜSTE eklenecektir, eski kararlar silinmez, "yerine geçti" diye işaretlenmesi gerekir)
- K-043 - 13.12.2026 - Bildirim kaydı `order_id` ve geçerli olduğu sürece düz `delivery_code` ile tutulur; ayrı tür/mesaj/payload alanı yoktur. Yönetici kalem kaldırma yolu `POST /harvest-lists/{list_id}/items/{item_id}/remove`, Alınmayan Siparişler sayfası `GET /groups/{group_id}/uncollected`, canlı sipariş toplamı `GET /harvest-lists/{list_id}/order/total` yolundadır.
- K-042 - 05.12.2026 - UC2 "onay bekleyen üyelik sayfası" ayrı bir yol değildir, /join/{invite_code} bu işi görür. Üretici başvurudan sonra buraya yönlendirilir, sayfa grup adını ve üyeliğin güncel durumunu gösterir.
- K-041 - 05.12.2026 - PR'lar varsayılan olarak "Rebase and merge" ile birleştirilir (düz geçmiş, merge commit yok). Dala main merge edilmişse "Squash and merge". (#18 bu karardan önce merge commit ile birleşti.)
- K-040 - 05.12.2026 - Giriş sonrası yönlendirme (next): yalnızca tek "/" ile başlayan iç yol kabul edilir ("//" ile başlayan ya da şema içeren reddedilir); güvensizse "/". Oturumsuz POST isteğinde /login yönlendirmesine next eklenmez. (K-039 önerildi, #20 birleşince geçersiz kaldı; yazılmadı.)
- K-037 - 03.12.2026 - scripts/test.sh, scripts/revision.sh ve tests/conftest.py varsayılanında yerel veritabanı adresi localhost yerine 127.0.0.1'dir (Windows'ta localhost önce ::1'e gider, Docker portu yalnızca 127.0.0.1'de açıktır).
- K-036 - 02.12.2026 - Her iş ayrı dalda, güncel main'den açılır; dal adı <isim>/<is-adi> biçimindedir (küçük harf, Türkçe karakter yok).
- K-035 - 02.12.2026 - Grup oluşturulurken alma süresi girilmezse 7 gün kaydedilir (üst sınır 7 gün). İsterlerin öncelikleri İsterler Raporu'nda verildiği gibidir.
- K-034 - 01.12.2026 - Arayüzde tarih gg.aa.yyyy, saat 24 saat düzeninde ss:dd (UTC+03:00), tutar 1.250,00 TL biçiminde gösterilir; sayfalar UTF-8 ve lang="tr".
- K-033 - 01.12.2026 - Belgelerde üyelik rol ve durumları Türkçe yazılır; manager/producer/consumer ve active/pending/rejected yalnızca veritabanı değerleridir.
- K-032 - 01.12.2026 - Hasat listesi kalemi miktarı 1–100.000 arası tam sayıdır; aynı ürün bir listeye ikinci kez eklenemez (409).
- K-031 - 01.12.2026 - Teslim kodu yalnızca oturumdaki tüketicinin kendi siparişiyle eşleşirse geçerlidir; başka hesabın kodu aynı genel hatayla reddedilir ve hatalı deneme sayılır.
- K-030 - 01.12.2026 - Grup Yöneticisi yalnızca siparişi olmayan hasat listesi kalemini kaldırabilir; siparişli kalemde HTTP 409.
- K-029 - 01.12.2026 - Teslim kodu geçerli olduğu sürece uygulama içi bildirimde düz metin görünür; kullanılınca ya da süresi dolunca bildirimden silinir. Veritabanında yalnızca kodun tek yönlü özeti tutulur.
- K-028 - 01.12.2026 - Son sipariş zamanı geçince ödenmemiş siparişler sayfa okunurken iptal edilir ve stok geri yazılır; arka plan işi yok. Sipariş durumlarına "iptal edildi" eklenir.
- K-027 - 01.12.2026 - Teslim noktası ekranında yalnızca kod girilir; hatalı kod sayacı oturumlu kullanıcıya bağlıdır (users'a alan), 5 hatalı denemede 15 dk kilit; etkin kodlar arasında yinelenen kod üretilmez.
- K-026 - 01.12.2026 - Pilot alan adı oracle.myalcyn.dev; DuckDNS kullanılmaz. .dev HSTS ön yükleme listesinde olduğu için nginx'teki HSTS satırı yorumda kalabilir.
- K-025 - 01.12.2026 - Hasat listesi taslak oluşturulur, kalemler eklenir, üretici "Listeyi yayınla" ile yayımlar; taslak tüketicilere görünmez. Yayından sonra üretici düzenleyemez; yalnızca Grup Yöneticisi uygunsuz kalemi kaldırabilir. harvest_lists'e durum alanı (taslak/yayında), POST /harvest-lists/{list_id}/publish.
- K-024 - 01.12.2026 - Ödeme, sipariş kaydedildikten sonra ayrı ekranda yapılır (GET/POST /orders/{order_id}/payment).
- K-023 - 01.12.2026 - Wireframe'ler altı ana ekranı gri tonlu ve düşük ayrıntılı gösterir; kesik çizgi HTMX ile güncellenen alanı gösterir.
- K-022 - 30.11.2026 - Desteklenen istemciler: Chrome, Edge, Firefox ve Safari'nin son iki ana sürümü.
- K-021 - 30.11.2026 - Pilot sunucusunun işletim sistemi Ubuntu Linux 26.04 Minimal (aarch64).
- K-020 - 30.11.2026 - Grup Yöneticisi kendi grubundaki hasat listelerinden uygunsuz kalemi kaldırabilir (ayrıntı K-030).
- K-019 - 30.11.2026 - Oturumlu her kullanıcı grup oluşturabilir; oluşturan aynı işlemde Grup Yöneticisi olur.
- K-018 - 30.11.2026 - Ön Sipariş Ver akışında paralel adım yok; stok tutarlılığı tek veritabanı işlemiyle sağlanır.
- K-017 - 30.11.2026 - UML'de alan kavramları Türkçe, kod tanımlayıcıları İngilizce (hoca onayladı; K-011 ile uyumlu).
- K-016 - 29.11.2026 - İster numaralandırması FR-4.x.y, NFR-5.x.y, BR-n, BL-n; numaralar yeniden kullanılmaz; kabul testleri bu numaralara bağlanır.
- K-015 - 30.11.2026 - Kayıt kuralları: `POST /register` CSRF doğrulamalıdır, ad-soyad (2-120 karakter), `email-validator` ile doğrulanan normalize benzersiz e-posta (çakışmada HTTP 409), 12-128 karakter parola (en az bir küçük harf, büyük harf, rakam ve özel karakter; Argon2 özeti) ve KVKK aydınlatma onayı (`kvkk_accepted_at` UTC kaydı) zorunludur. Başarılı kayıtta oturum döndürülerek doğrudan 30 günlük oturum başlatılır.
- K-014 - 30.11.2026 - Giriş güvenliği: Argon2 parola özeti, `tarladan_session` imzalı çerezi (30 gün, HttpOnly, SameSite=Lax, prod'da Secure), POST formlarında CSRF zorunluluğu ve 5 hatalı denemede 15 dakika hesap kilidi. (K-008 ve güvenlik hedefleriyle uyumlu)
- K-013 - 27.11.2026 - Tuna'nın CLAUDE.md ve docs/devir-tuna.md dosyaları onun branch'i üzerinden main'e girer, diğer üyeler bu dosyaları düzenlemez.
- K-012 - 25.11.2026 - Şema yönetimi Alembic ile yapılacaktır. 
- K-011 - 25.11.2026 - Kod tanımlayıcıları ve URL yolları İngilizce, arayüz metinleri Türkçe. (Önceki açık karar kapatıldı)
- K-010 - 25.11.2026 - Biçimlendirme ve lint için ruff kullanılır (`ruff format`, `ruff check`). (Önceki açık karar kapatıldı)
- K-009 - 19.11.2026 - Alma süresi dolumu sayfa açılışında hesaplanır, zamanlanmış iş/arka plan servisi kullanılmayacaktır.
- K-008 - 19.11.2026 - Giriş çerezi 30 gün geçerlidir, sonra yeniden giriş gereklidir. (Fizibilite Tablo 15'teki oturum zaman aşımıyla uyumlu)
- K-007 - 19.11.2026 - Son sipariş tarihini üretici, listeyi açarken belirler. Tarih geçince yeni sipariş alınmaz ve listeyi yalnızca sipariş verenler görür.
- K-006 - 19.11.2026 - Tüketici davet bağlantısıyla onaysız katılır, yalnızca üretici başvurusu onaylanır.
- K-005 - 18.11.2026 - Pilot tamamen simüle edilecektir: 1 üretici, 3 tüketici, Grup Yöneticisi bir ekip üyesi olacak şekilde; 21-31 Aralık 2026, en az 2 tam haftalık döngü. Teslim noktası bir ekip üyesinin bilgisayarındaki tarayıcı sayfasıyla simüle edilir.
- K-004 - 17.11.2026 - E-posta bildirimi eklenmeyecektir, bildirimler yalnızca uygulama içi olacaktır.
- K-003 - 17.11.2026 - Ödeme yalnızca simüle edilecektir, sağlayıcı ve kart verisi yok. (iyzico sandbox planının yerine geçti)
- K-002 - Kasım 2026 - Akıllı dolap gerçekten kullanılmayacaktır, kod ekranda doğrulanacaktır ve "bölme açıldı" simüle edilecektir. (mini PC + otomatik dolap tasarımının yerine geçti)
- K-001 - Kasım 2026 - Teknoloji yığını yukarıdaki gibidir. Gerekçeler Fizibilite Raporu'nda Tablo 6'da yer alır.
