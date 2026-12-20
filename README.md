# Tarladan Teslim

Küçük üreticilerin ürünlerini yakın çevrelerindeki tüketicilere haftalık ön sipariş düzeniyle aracısız
satabilmesi için geliştirilen, kural tabanlı ve mobil uyumlu bir web uygulaması. Üretici hasat listesini açar,
tüketici ön sipariş verir, ürünler teslim noktasındaki dolaplara bırakılır ve tüketici ürününü siparişe özel
teslim koduyla alır. Model, Finlandiya'daki REKO yerel gıda gruplarından esinlenir.

Gazi Üniversitesi Teknoloji Fakültesi, Bilgisayar Mühendisliği - BMT-315 Yazılım Mühendisliği - Şube 2 -
2026-2027 Güz

> Bu dönem pilot, gönüllü öğrencilerle simülasyon olarak yürütülür: ödeme ve dolap kapağının açılması
> simüle edilir, gerçek ürün ya da para el değiştirmez.

## Belgeler

- [PROJECT.md](PROJECT.md): amaç, use-case'ler, iş kuralları, kapsam, teknoloji, kararlar
- [TODO.md](TODO.md): fazlara ve haftalara bölünmüş yapılacaklar

## Dokümantasyon ve görseller

- [ER diyagramı — genel bakış](docs/diagrams/er-diagram-overview.svg) ([PNG](docs/diagrams/er-diagram-overview.png), [PDF](docs/diagrams/er-diagram-overview.pdf))
- [ER diyagramı — ayrıntılı](docs/diagrams/er-diagram-detailed.svg) ([PNG](docs/diagrams/er-diagram-detailed.png), [PDF](docs/diagrams/er-diagram-detailed.pdf))
- [Diyagram kaynakları ve yeniden üretme](docs/diagrams/README.md)
- [Ekran görüntüleri](docs/screenshots/README.md): README ve rapor görselleri burada tutulur
- [Dokümantasyon indeksi](docs/README.md)

## Ekip

| Üye | Rol |
| --- | --- |
| Recep Tuna Göldal | Proje Yöneticisi ve Frontend Geliştiricisi |
| Yunus Berke Bakır | Backend Geliştiricisi |
| Eren Karaduman | Veritabanı ve Test Sorumlusu |
| Murat Yalçın | Altyapı ve Dağıtım Sorumlusu |

## Teknolojiler

- **Backend:** FastAPI (Python 3.13)
- **Frontend:** Jinja2 şablonları, htmx 2.0.11 (depoya gömülü / vendored)
- **Veritabanı:** PostgreSQL 18.6 (Compose servisi), SQLAlchemy 2.1.6 + psycopg 3.3.6, Alembic migration'ları
- **Paketleme:** [uv](https://docs.astral.sh/uv/), kilit dosyası depoda
- **Dağıtım:** Docker / Docker Compose, nginx ters proxy, Let's Encrypt TLS, Oracle Cloud Arm (Always Free)

## Klasör yapısı

```
app/
  config.py            ortam değişkenlerinden okunan ayarlar
  db.py                async veritabanı motoru ve oturumlar
  main.py              rotalar ve uygulama kurulumu
  templating.py        ortak Jinja2 render yardımcısı
  models/              SQLAlchemy modelleri (Base hazır)
  templates/           Jinja2 şablonları
  static/              CSS ve depoya gömülü htmx
migrations/            Alembic migration zinciri
tests/                 pytest testleri
Makefile               kısa geliştirme komutları
scripts/               migration ve test yardımcıları
nginx/
  Dockerfile           nginx imajı
  conf.d/default.conf  geliştirme ters proxy ayarı (HTTP)
  prod.conf            canlı ters proxy ayarı (80/443 + TLS)
alembic.ini            Alembic yapılandırması
docker-compose.yml     geliştirme compose kurulumu
docker-compose.prod.yml canlı compose eklentisi (443, TLS, certbot)
Dockerfile             çok aşamalı uygulama imajı
.env.example           ortam değişkenleri şablonu
pyproject.toml         bağımlılıklar
uv.lock                kilitli sürümler
letsencrypt/           çalışma zamanı sertifikaları (git dışında)
certbot-www/           ACME doğrulama dosyaları (git dışında)
```

## Ortamlar

| Ortam | Komut | Adres |
|---|---|---|
| Yerel (uv) | `uv run uvicorn app.main:app --reload` | <http://127.0.0.1:8000> |
| Geliştirme (Docker) | `docker compose up --build` | <http://127.0.0.1:8080> |
| Canlı (Docker + TLS) | `docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build` | `https://example.com` |

Canlı komut, ilk sertifika alındıktan sonra kullanılır; ilk kurulum adımları
aşağıdadır.

## Ortam değişkenleri

`.env.example` dosyasını `.env` olarak kopyala ve en azından
`POSTGRES_PASSWORD`, `SESSION_SECRET` ve `DATABASE_URL` değerlerini düzenle.

Oturum imzası için tahmin edilemez bir anahtar üret:

```bash
openssl rand -hex 32
```

Bu değeri `SESSION_SECRET` olarak kullan. En az 32 karakter olmalıdır; eksikse
uygulama açılmaz.

- Geliştirmede `SESSION_COOKIE_SECURE=false`.
- Canlıda nginx TLS sonlandırdığı için `SESSION_COOKIE_SECURE=true` kullan.
- `.env` gitignore'dadır; anahtarları depoya ekleme.

## Yerelde uv ile çalıştırma

Gerekenler: Python 3.13, [uv](https://docs.astral.sh/uv/getting-started/installation/) ve çalışan bir
PostgreSQL.

```bash
cp .env.example .env
# Bilgisayarında doğrudan çalıştırırken DATABASE_URL'de db:5432 yerine 127.0.0.1:5433 kullan.
# (localhost değil: Windows'ta localhost önce ::1'e gider, Docker portu yalnızca 127.0.0.1'de açık.)
docker compose up -d db
uv sync
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

<http://127.0.0.1:8000> adresini aç. `.env` dosyası gitignore'dadır.

## Geliştirme ortamı (Docker)

Geliştirme için HTTP ve `8080` kullanılır. TLS, alan adı ve certbot bu ortamda
gerekmez; `certbot` servisi `tools` profilinde olduğu için normal başlatmada
çalışmaz.

```bash
cp .env.example .env
# .env dosyasını düzenle ve POSTGRES_PASSWORD için örnek olmayan bir parola belirle.
docker compose up --build
```

<http://127.0.0.1:8080> adresini aç. Dışarıya açılan tek servis nginx'tir;
istekleri Compose ağı üzerinden uygulamaya iletir. Uygulamanın `8000` portu
bilgisayara açılmaz. İmajlar uygulama kodunu içerdiği için bind mount gerekmez.
`HTTP_PORT` verilmezse `8080` kullanılır.

Canlı ortam için aşağıdaki bölümü kullan; orada portlar `80`/`443` ve TLS
etkindir.

## Test ve veritabanı migration'ları

Şema Alembic ile yönetilir. `docker compose up` çalışırken `migrate` servisi
`alembic upgrade head` komutunu bir kez çalıştırır ve başarıyla çıkar; `web`
ancak bu işlem bittikten sonra başlar. `docker compose ps -a` içinde `migrate`
servisinin `Exited (0)` olması normaldir.

Kısa komutlar (kabukta `export` gerekmez):

| Komut | Ne yapar |
|---|---|
| `make migrate` | Geliştirme veritabanına bekleyen migration'ları uygular |
| `make seed` | Ürün kataloğu örnek verisini geliştirme veritabanına ekler |
| `make demo-seed` | Demo kullanıcıları, grubu ve açık hasat listesini oluşturur (parola `DEMO_PASSWORD` ile verilir) |
| `make revision m="..."` | Model değişikliğinden migration üretir ve dev DB'ye uygular |
| `make backup` | Veritabanı yedeğini `backups/` altına alır |
| `make test` | Test veritabanını oluşturur, migration'ları uygular, pytest çalıştırır |
| `make prod-up` | Canlı Compose dosyalarıyla derler, başlatır ve migration'ı çalıştırır |
| `make prod-migrate` | Canlı veritabanına yalnızca migration uygular |

Örnekler:

```bash
make revision m="add groups"
# migrations/versions/... dosyasını incele, gerekirse düzelt

make migrate
make seed
make test
```

`make seed`, `scripts/seed_catalog.sql` dosyasını `ON CONFLICT DO NOTHING` ile
uygular; aynı komut birden fazla kez çalıştırılabilir.

Demo verisi için önce migration'ları uygulayın, sonra güçlü bir demo parolası
vererek komutu çalıştırın:

```bash
make migrate
DEMO_PASSWORD='GucluParola123!' make demo-seed
```

`make demo-seed` idempotenttir: 1 Grup Yöneticisi, 1 Üretici, 3 Tüketici,
`Demo Yerel Gıda Grubu`, yayında örnek bir hasat listesi ve farklı durumlarda
5 örnek sipariş (ödeme bekleyen, ödenmiş, teslimata hazır, teslim edilmiş ve
alınmamış) oluşturur. Teslimata hazır siparişin bildirimi ve teslim kodu da
oluşturulur. Mevcut demo kayıtları ikinci çalıştırmada çoğaltılmaz. Demo hesaplarının e-postaları
komut çıktısında listelenir; parola depoya yazılmaz. NFR-5.1.3 performans
ölçümü için toplu veri eklemek üzere `make demo-seed ARGS=--bulk` kullanılabilir.

`make test` ek pytest argümanlarını kabul eder:

```bash
make test ARGS="-k auth"
```

Model değişikliği ile migration dosyası aynı commit'te olmalıdır. Uygulanmış bir
migration dosyası sonradan düzenlenmez; yeni revision eklenir.

Script'ler `.env` dosyasını yalnızca kendi içinde okur; Compose'a `db:5432`,
host'dan çalışan Alembic/pytest komutlarına `127.0.0.1:5433` URL'sini kendileri
verir (Windows'ta `localhost` önce `::1`'e gittiği ve Docker portu yalnızca
127.0.0.1'de açık olduğu için `localhost` kullanılmaz). Bu yüzden `export DATABASE_URL=...` yapılmamalıdır. `make test` test
veritabanını (`TEST_DB_NAME`, varsayılan `tarladan_test`) yoksa otomatik
oluşturur.

Kod kontrolü:

```bash
uv run ruff check .
uv run ruff format --check .
```

GitHub Actions her PR'da lint, migration ve pytest çalıştırır. Testler CI'da
geçici bir `postgres:18.6-alpine` servisine karşı çalışır; yerelde dev
veritabanına dokunulmaz.

## Canlı ortam (Oracle + Let's Encrypt)

Bu kurulum nginx'i `80`/`443` üzerinde çalıştırır, Let's Encrypt sertifikası
alır ve sertifikaları konteyner içinde otomatik yeniler. Sunucuda cron veya
systemd servisi gerekmez.

### Gereksinimler

- Alan adı (örneğin `example.com`) ve sunucunun rezerve genel IP'sine işaret
  eden A kaydı. `www` kullanılacaksa onun için de kayıt ekle.
- Oracle VCN Security List/NSG: TCP `80` ve `443` giriş izinleri.
- Sunucu güvenlik duvarı: TCP `80` ve `443` izinleri.
- Port `80` kalıcı olarak açık kalmalıdır. Sertifika yenileme için HTTP-01
  doğrulaması kullanır.
- `.env` içinde güçlü bir `POSTGRES_PASSWORD` ve `SESSION_SECRET` bulunmalı;
  `SESSION_COOKIE_SECURE=true` ayarlanmalı.
- Docker Compose `2.24` veya üzeri 

Önce `nginx/prod.conf` içindeki `example.com` ve `www.example.com` değerlerini
gerçek alan adlarınla değiştir. `www` kullanmıyorsan hem `prod.conf` içindeki
`www.example.com` değerini hem de aşağıdaki certbot komutlarındaki
`-d www.example.com` kısmını kaldır. Sertifika yolu
(`/etc/letsencrypt/live/example.com/...`) ile certbot'un `--cert-name` değeri
aynı olmalıdır.

### 1. Çalışma dizinlerini oluştur

```bash
mkdir -p letsencrypt certbot-www/.well-known/acme-challenge
chmod 700 letsencrypt
```

`letsencrypt/` ve `certbot-www/` git ve Docker build bağlamı dışındadır,
sertifika ve özel anahtarları asla depoya eklemeyin.

### 2. Geçici HTTP yapılandırmasıyla başlat

İlk sertifika alınmadan nginx TLS yapılandırmasıyla başlayamaz. Bu yüzden önce
yalnızca HTTP çalıştırılır:

```bash
HTTP_PORT=80 docker compose up -d --build db web nginx
```

ACME yolunu test et:

```bash
echo ok > certbot-www/.well-known/acme-challenge/test
curl http://example.com/.well-known/acme-challenge/test
```

`ok` dönmeli, yönlendirme veya 404 olmamalı.

### 3. Sertifikayı al

Önce deneme (dry-run) yap. Let's Encrypt oran sınırları vardır; gerçek sertifika
istemeyi tekrarlama.

```bash
docker compose run --rm --no-deps certbot certonly \
  --dry-run \
  --webroot -w /var/www/certbot \
  --cert-name example.com \
  -d example.com -d www.example.com \
  --email admin@example.com \
  --agree-tos --no-eff-email
```

Dry-run başarılıysa `--dry-run` satırını kaldırarak gerçek sertifikayı al:

```bash
docker compose run --rm --no-deps certbot certonly \
  --webroot -w /var/www/certbot \
  --cert-name example.com \
  -d example.com -d www.example.com \
  --email admin@example.com \
  --agree-tos --no-eff-email
```

Sertifika, özel anahtar ve yenileme ayarı `letsencrypt/` altına yazılır.

### 4. Canlı yapılandırmaya geç

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

Bu komut:

- `nginx/prod.conf` dosyasını nginx'e bağlar,
- `80` ve `443` portlarını açar,
- nginx'in periyodik yeniden yükleme döngüsünü başlatır,
- `certbot-renew` servisini başlatır.

### 5. Doğrula

```bash
curl -I http://example.com
curl -I https://example.com
curl -s https://example.com/healthz
curl -s https://example.com/readyz

openssl s_client -connect example.com:443 -servername example.com \
  </dev/null 2>/dev/null | openssl x509 -noout -subject -dates -issuer
```

Beklenenler:

- HTTP istekleri HTTPS'e yönlenir; yalnızca ACME yolu ve `/nginx-health`
  yönlenmez.
- HTTPS geçerli bir Let's Encrypt sertifikası döndürür.
- Sayfadaki CSS/htmx adresleri `https://` ile üretilir.
- `docker compose ps` içinde `nginx`, `web`, `db` sağlıklı; `certbot-renew`
  çalışıyor olur.

HTTPS doğrulandıktan sonra `nginx/prod.conf` içindeki yorumlu HSTS satırını
açabilirsin. Test sırasında kısa bir `max-age` ile başlayıp sonra artır.

### Otomatik yenileme

- `certbot-renew` açılışta ve ardından her 12 saatte bir `certbot renew`
  çalıştırır. Sertifika süresi gelmediyse işlem yapmaz.
- nginx her 6 saatte bir `nginx -t && nginx -s reload` çalıştırır. Böylece
  yenilenen sertifika kesintisiz olarak devreye girer.
- İki servis de `restart: unless-stopped` ile yeniden başlatmaya dayanıklıdır.
- Logları izle:

  ```bash
  docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f certbot-renew
  ```

- Yenileme başarısız olsa bile konteyner çalışmaya devam eder. Bu yüzden
  sertifika süresini harici bir izleme ile takip et; Docker sağlık durumu tek
  başına TLS'i garanti etmez.
- `letsencrypt/` dizinini (hesap anahtarı, sertifikalar ve yenileme ayarları)
  yedekle. Bu dizin kaybolursa nginx TLS yapılandırmasıyla açılamaz; önce HTTP
  bootstrap adımlarını tekrar uygula veya yedeği geri yükle.
- Port `80` her zaman açık kalmalıdır.

### Güncelleme

```bash
git pull
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

`rsync` ile dağıtım yapıyorsan `letsencrypt/` ve `certbot-www/` dizinlerini
hariç tut; bunlar sunucuya ait durumdur, kaynak kod değildir.

### Sorun giderme

- **nginx açılmıyor:** `nginx/prod.conf` sertifika dosyalarını bekliyor olabilir.
  Sertifikayı HTTP bootstrap ile al veya `letsencrypt/` yedeğini geri yükle.
- **HTTP-01 başarısız:** DNS kaydı, VCN'de 80 portu ve sunucu güvenlik duvarı
  kontrol edilmeli. Cloudflare kullanılıyorsa sertifika alınırken DNS-only modu
  kullan.
- **502 Bad Gateway:** nginx çalışıyor ama `web` erişilemiyor; `docker compose ps`
  ve `docker compose logs web` kontrol edilmeli.
- **Sertifika yenilenmiyor:** `certbot-renew` loglarına ve port 80 erişimine bak.
  Denemeler için `--dry-run` kullan.

## Veritabanı

PostgreSQL, resmî `postgres:18.6-alpine` imajıyla `db` Compose servisi olarak çalışır. Özel bir veritabanı
imajı yoktur: yapılandırma ortam değişkenleri ve adlandırılmış bir volume'den oluşur.

- Veri volume'ü `/var/lib/postgresql` yoluna bağlanır. PostgreSQL 18 kümesini
  `/var/lib/postgresql/18/docker` altında tutar; volume tüm üst dizini kapsar.
- `5433` portu (`POSTGRES_PORT` ile değiştirilebilir) yalnızca `127.0.0.1` üzerinde, `psql` gibi araçlar
  için açılır. Makine dışından erişilemez.
- Uygulama `DATABASE_URL` ile bağlanır (async SQLAlchemy + psycopg). Motor bağlantıları gerektiğinde açar,
  bu yüzden uygulama veritabanı yokken de başlayabilir.
- Henüz şema yoktur. Başlangıçta tablo oluşturulmaz; modeller ve şema değişiklikleri sonraki adımdır.
- `POSTGRES_*` değerleri yalnızca volume ilk kez oluşturulurken geçerli olur. Sonradan değiştirmek için
  rol/veritabanını değiştirmek ya da volume'ü yeniden oluşturmak gerekir.

Yararlı komutlar:

```bash
docker compose logs -f db
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dt"'
curl localhost:8080/readyz
```

`/healthz` veritabanına bağlı olmayan canlılık kontrolüdür. `/readyz` `SELECT 1` çalıştırır ve veritabanına
ulaşılamazsa 503 döner.

Veri volume'ü `docker compose down` sonrasında da kalır. `docker compose down -v` volume'ü ve içindeki her
şeyi siler.

Canlı ortamda yönetilen bir PostgreSQL servisi tercih edilmelidir. Veritabanı kendi sunucumuzda çalışıyorsa
otomatik yedekleme ve denenmiş geri yükleme zorunludur; tek başına bir Docker volume'ü yedek değildir.

## nginx

Geliştirmede proxy `8080` portunu dinler ve HTTP kullanır; ayarı
`nginx/conf.d/default.conf` dosyasından imaja gömülür. Canlı ortamda
`docker-compose.prod.yml` ile `80`/`443` açılır ve `nginx/prod.conf` salt-okunur
olarak konteynere bağlanır. Canlı yapılandırma TLS sonlandırır, HTTP'yi HTTPS'e
yönlendirir ve sertifika yenilemesi için ACME yolunu sunar.

`/static/` altındaki istekleri nginx, imaja gömülü dosyalardan doğrudan ve bir
saatlik önbellek süresiyle sunar. Uygulama kendi `/static` bağlantısını korur,
böylece Uvicorn doğrudan çalıştırıldığında da çalışır; Compose'da bu istekleri
önce nginx karşılar. Yanıtlar gzip ile sıkıştırılır.

Yararlı komutlar:

```bash
docker compose exec nginx nginx -t     # geliştirme ayarını doğrula
docker compose exec nginx nginx -T     # birleşik ayarı göster
docker compose logs -f nginx           # erişim ve hata günlükleri
```

Geliştirme ayarını ya da `app/static/` altındaki dosyaları değiştirdikten sonra
servisi yeniden derle:

```bash
docker compose up -d --build nginx
```

Canlı ortamda ayar bağlandığı için yeniden derleme gerekmez; konteyneri yeniden
oluşturmak yeterlidir:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d nginx
```

`web` servisi `FORWARDED_ALLOW_IPS=*` ayarladığı için Uvicorn yönlendirilmiş başlıklara güvenir. Bu yalnızca
`8000` portu dışarı açılmadığı sürece güvenlidir; Compose'da durum budur.

## Uç noktalar

| Yol | Açıklama |
|-----------------|---------------------------------------------------|
| `/`             | htmx merhaba formunu içeren HTML sayfası          |
| `/hello`        | htmx'e dönen HTML parçası (`?name=...`)           |
| `/healthz`      | Uygulama imajının kullandığı JSON canlılık kontrolü |
| `/readyz`       | Veritabanını da içeren JSON hazırlık kontrolü     |
| `/nginx-health` | nginx imajının kullandığı düz metin sağlık kontrolü |

## ARM64 / Oracle Ampere A1

İmajlar hedef mimariyle uyumlu olmalıdır. `python:3.13-slim`, uv imajı, `nginx:1.30.6-alpine` ve
`postgres:18.6-alpine` çok mimarilidir; sabitlenmiş tüm Python bağımlılıkları (`psycopg-binary` dahil)
ARM64 paketleriyle gelir.

- **Hedef makinede derleme:** `docker compose up --build` otomatik olarak makinenin mimarisine göre
  derler (Ampere'de arm64).
- **x86 üzerinde ARM sunucu için derleme:** Buildx kullanılır; derleme emülasyonla çalışır ve belirgin
  biçimde yavaştır:

  ```bash
  docker buildx build --platform linux/arm64 \
    -t tarladan-teslim-web:dev .
  docker buildx build --platform linux/arm64 \
    -f nginx/Dockerfile -t tarladan-teslim-nginx:dev .
  ```

## Katkı kuralları

- Her üye kendi branşında çalışır, main branşı korunur.
- Birleştirmeden önce en az bir üye pull request'i inceler ve testler geçmelidir.
- Şifre ve anahtarlar `.env` dosyasında tutulur, `.env` depoya eklenmemelidir.
- `letsencrypt/` ve `certbot-www/` depoya eklenmemelidir. Sertifika ve özel anahtarlar
  sunucuda kalmalıdır.

## Sıradaki adımlar

- Veritabanı modelleri ve şema
- Yedekleme, izleme ve operasyon
- Ayrıntılı plan: [TODO.md](TODO.md)
