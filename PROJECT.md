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
- Alma süresi en çok 7 gündür (grup ayarı; ekip önerisi 6-7 gün). Süre dolmadan 1 gün önce tüketiciye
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
- Ürün ve üretici denetimi (gıda güvenliği/kalite)

## Teknoloji (sürümler sabitlenir)
Python 3.13.18 + uv 0.13.6, FastAPI 0.162.0 (Starlette 1.10.0), Uvicorn 0.54.0, Jinja2 3.1.6,
HTMX 2.0.11, PostgreSQL 18.6, SQLAlchemy 2.1.6, psycopg 3.3.6, pytest 9.2.0, nginx 1.30.6,
Docker Engine 29, Oracle Cloud Arm (Always Free), DuckDNS alt alan adı + Let's Encrypt.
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
  main.py        rotalar ve uygulama kurulumu
  templates/     Jinja2 şablonları
  static/        CSS ve depoya gömülü (vendored) htmx
nginx/           ters proxy imajı ve ayarı
Dockerfile, docker-compose.yml   app + nginx + postgres
.env.example     ortam şablonu (.env gitignore'da)
pyproject.toml, uv.lock          bağımlılıklar ve kilitli sürümler
```
- Veritabanı erişimi async SQLAlchemy + psycopg ile. Yeni kod bu düzene uyar.
- htmx depoda (app/static) duruyor. CDN bağlantısı eklenmez.
- Henüz tablo/şema yok, modeller sıradaki adım.
- Mevcut uç noktalar: `/`, `/hello` (htmx örneği), `/healthz`, `/readyz`, `/nginx-health`.

## Komutlar
- Yerelde çalıştır (uv): `docker compose up -d db` → `uv sync` → `uv run uvicorn app.main:app --reload` → http://127.0.0.1:8000
  (uv ile çalıştırırken .env'deki DATABASE_URL'de `db:5432` yerine `localhost:5433` kullanılır)
- Docker ile çalıştır: `docker compose up --build` → http://127.0.0.1:8080
- Test: [pytest kurulunca doldur, örn. uv run pytest]
- Biçimlendir: [ekip kararı]

## Kod kuralları
- Arayüz metinleri Türkçe. Uygulamada "halka" değil "grup" kelimesi kullanılır.
- Kod içi adlandırma dili: mevcut iskelet ve README İngilizce. [Ekip onayı: İngilizce devam mı?]
- [Aynı hata iki kez yapılınca buraya kural ekle]

## AI araçları için çalışma kuralları
- Kapsam dışı listesindeki hiçbir şeyi ekleme. Gerekli görürsen dur ve sor.
- İstenen görev dışındaki dosyaları değiştirme.
- İş kuralları ya da kararlarla çelişen bir istek gelirse uygulamadan önce çelişkiyi söyle.

## Kararlar (yeni karar EN ÜSTE eklenecektir, eski kararlar silinmez, "yerine geçti" diye işaretlenmesi gerekir)
- K-009 - 19.11.2026 - Alma süresi dolumu sayfa açılışında hesaplanır, zamanlanmış iş/arka plan servisi yok. (Gerekçe: en basit yol, ek servis yok)
- K-008 - 19.11.2026 - Giriş çerezi 30 gün geçerlidir, sonra yeniden giriş gereklidir. (Fizibilite Tablo 15'teki oturum zaman aşımıyla uyumlu)
- K-007 - 19.11.2026 - Son sipariş tarihini üretici, listeyi açarken belirler. Tarih geçince yeni sipariş alınmaz ve listeyi yalnızca sipariş verenler görür.
- K-006 - 19.11.2026 - Tüketici davet bağlantısıyla onaysız katılır, yalnızca üretici başvurusu onaylanır.
- K-005 - 18.11.2026 - Pilot tamamen simüle: 1 üretici, 3 tüketici, Grup Yöneticisi bir ekip üyesi; 21-31 Aralık 2026, en az 2 tam haftalık döngü. Teslim noktası bir ekip üyesinin bilgisayarındaki tarayıcı sayfasıyla simüle edilir.
- K-004 - 17.11.2026 - E-posta bildirimi eklenmeyecektir, bildirimler yalnızca uygulama içi olacaktır.
- K-003 - 17.11.2026 - Ödeme yalnızca simüle edilecektir, sağlayıcı ve kart verisi yok. (iyzico sandbox planının yerine geçti)
- K-002 - Kasım 2026 - Akıllı dolap gerçekten kullanılmayacaktır, kod ekranda doğrulanır, "bölme açıldı" simüle edilir. (mini PC + otomatik dolap tasarımının yerine geçti)
- K-001 - Kasım 2026 - Teknoloji yığını yukarıdaki gibidir. Gerekçeler Fizibilite Raporu'nda Tablo 6'da yer alır.
