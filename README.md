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
- **Veritabanı:** PostgreSQL 18.6 (Compose servisi, bağlantı katmanı hazır)
- **Paketleme:** [uv](https://docs.astral.sh/uv/), kilit dosyası depoda
- **Dağıtım:** Docker / Docker Compose, nginx ters proxy, Oracle Cloud Arm (Always Free)

## Klasör yapısı

```
app/
  config.py            ortam değişkenlerinden okunan ayarlar
  db.py                async veritabanı motoru ve oturumlar
  main.py              rotalar ve uygulama kurulumu
  templates/           Jinja2 şablonları
  static/              CSS ve depoya gömülü htmx
nginx/
  Dockerfile           nginx imajı
  conf.d/default.conf  ters proxy ayarı
Dockerfile             çok aşamalı uygulama imajı
docker-compose.yml     app + nginx + postgres compose kurulumu
.env.example           ortam değişkenleri şablonu
pyproject.toml         bağımlılıklar
uv.lock                kilitli sürümler
```

## Yerelde uv ile çalıştırma

Gerekenler: Python 3.13, [uv](https://docs.astral.sh/uv/getting-started/installation/) ve çalışan bir
PostgreSQL.

```bash
cp .env.example .env
# Bilgisayarında doğrudan çalıştırırken DATABASE_URL'de db:5432 yerine localhost:5433 kullan.
docker compose up -d db
uv sync
uv run uvicorn app.main:app --reload
```

<http://127.0.0.1:8000> adresini aç. `.env` dosyası gitignore'dadır.

## Docker ile çalıştırma

```bash
cp .env.example .env
# .env dosyasını düzenle ve POSTGRES_PASSWORD için örnek olmayan bir parola belirle.
docker compose up --build
```

<http://127.0.0.1:8080> adresini aç. Dışarıya açılan tek servis nginx'tir; istekleri Compose ağı üzerinden
uygulamaya iletir. Uygulamanın `8000` portu bilgisayara açılmaz. İmajlar uygulama kodunu içerdiği için
bind mount gerekmez.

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

Proxy yerelde `8080` portunu dinler ve dinamik istekleri `web:8000` adresine iletir. Ayarı
`nginx/conf.d/default.conf` dosyasından imaja gömülür.

`/static/` altındaki istekleri nginx, imaja gömülü dosyalardan doğrudan ve bir saatlik önbellek süresiyle
sunar. Uygulama kendi `/static` bağlantısını korur, böylece Uvicorn doğrudan çalıştırıldığında da çalışır;
Compose'da bu istekleri önce nginx karşılar. Yanıtlar gzip ile sıkıştırılır.

Yararlı komutlar:

```bash
docker compose exec nginx nginx -t     # ayarı doğrula
docker compose exec nginx nginx -T     # birleşik ayarı göster
docker compose logs -f nginx           # erişim ve hata günlükleri
```

Ayarı ya da `app/static/` altındaki dosyaları değiştirdikten sonra servisi yeniden derle:

```bash
docker compose up -d --build nginx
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
- Şifre ve anahtarlar `.env` dosyasında tutulur, `.env` depoya eklenmez.

## Sıradaki adımlar

- Veritabanı modelleri ve şema
- HTTPS ve dağıtım
- Ayrıntılı plan: [TODO.md](TODO.md)
