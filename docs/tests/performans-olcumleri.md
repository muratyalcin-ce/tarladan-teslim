# Performans ölçümleri

Bu belge, İsterler Raporu'ndaki performans isterlerinin ölçüm adımlarını ve
sonuçların kaydedileceği tabloları içerir.

## İsterler

| İster | Hedef | Ölçüm |
| --- | --- | --- |
| NFR-5.1.1 | Hasat listesi, ön sipariş ve Siparişlerim sayfaları mobil tarayıcıda ortalama < 3 sn | Her sayfa için 5 ölçüm ortalaması |
| NFR-5.1.2 | 10 eşzamanlı kullanıcıda isteklerin en az %95'i ≤ 1 sn | 10 eşzamanlı istek |
| NFR-5.1.3 | 100 hasat listesi ve 1.000 sipariş varken NFR-5.1.1 hedefleri | Toplu demo verisiyle aynı ölçüm |

## Ön hazırlık

1. Veritabanını ve uygulamayı çalıştırın:

   ```bash
   make migrate
   DEMO_PASSWORD='GucluParola123!' make demo-seed
   ```

2. NFR-5.1.3 için toplu veriyi ekleyin:

   ```bash
   DEMO_PASSWORD='GucluParola123!' make demo-seed ARGS=--bulk
   ```

3. Uygulamayı yerelde veya pilot sunucusunda açın. Örneğin yerelde
   `http://127.0.0.1:8080` (Docker) ya da `http://127.0.0.1:8000` (`uv`).

## Ölçüm aracı

`scripts/measure_performance.py`, tüketici hesabıyla giriş yapar; açık hasat
listesini, ön sipariş sayfasını ve `/orders` sayfasını bulur; NFR-5.1.1 için
sayfaları sırayla ölçer ve NFR-5.1.2 için 10 eşzamanlı istek gönderir:

```bash
uv run python scripts/measure_performance.py \
  --base-url http://127.0.0.1:8080 \
  --email demo-tuketici1@example.com \
  --password 'GucluParola123!'
```

Varsayılanlar: 5 sıralı ölçüm, 10 eşzamanlı istek, 10 sn zaman aşımı.
Sonuçlar Markdown tablo olarak ekrana yazılır; bu dosyadaki ilgili bölüme
yapıştırın.

Gerçek mobil cihaz/tarayıcı ölçümü (NFR-5.1.1'in doğrulama yöntemi) ayrıca
tarayıcı geliştirici araçlarıyla 5 kez yapılmalı ve bu tabloya eklenmelidir.
Ölçümler gerçek sonuçlarla doldurulmadan "geçti" olarak işaretlenmemelidir.

## Sonuçlar — yerel / Docker

Ölçüm tarihi: _(doldurulacak)_
Ortam: _(doldurulacak)_
Veri: _(demo / toplu)_

_(`measure_performance.py` çıktısı buraya eklenecek)_

## Sonuçlar — pilot sunucusu

Ölçüm tarihi: _(doldurulacak)_
Ortam: _(doldurulacak)_
Veri: _(demo / toplu)_

_(`measure_performance.py` çıktısı buraya eklenecek)_

## Mobil tarayıcı ölçümü (NFR-5.1.1)

Cihaz/tarayıcı: _(doldurulacak)_
Sayfalar: hasat listesi, ön sipariş, Siparişlerim

| Sayfa | 1 | 2 | 3 | 4 | 5 | Ortalama | Hedef |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Hasat listesi | | | | | | | < 3 sn |
| Ön sipariş | | | | | | | < 3 sn |
| Siparişlerim | | | | | | | < 3 sn |
