# Diyagramlar

Bu klasör Tarladan Teslim'in veri modeli diyagramlarını içerir.

| Dosya | Kullanım |
| --- | --- |
| `er-diagram-overview.svg` / `.png` / `.pdf` | Rapor gövdesi ve sunum için sade görünüm: varlıklar, anahtarlar ve ilişkiler |
| `er-diagram-detailed.svg` / `.png` / `.pdf` | Rapor eki / veri sözlüğü için tüm ana alanlar |
| `*.puml` | PlantUML kaynak dosyaları |

SVG dosyaları vektörel olduğu için PDF/Word raporlarında önerilir; PNG dosyaları
sunum ve hızlı paylaşım, PDF dosyaları doğrudan rapora ekleme içindir.

## Yeniden üretme

Gereken: PlantUML ve Graphviz.

```bash
plantuml -tsvg docs/diagrams/er-diagram-overview.puml \
                 docs/diagrams/er-diagram-detailed.puml

plantuml -tpng -Sdpi=220 docs/diagrams/er-diagram-overview.puml \
                          docs/diagrams/er-diagram-detailed.puml

plantuml -tpdf docs/diagrams/er-diagram-overview.puml \
                 docs/diagrams/er-diagram-detailed.puml
```

## Rapor için önerilen altyazılar

- **Şekil 1:** Tarladan Teslim veri modeli - genel bakış.
- **Şekil 2:** Tarladan Teslim veri modeli - ayrıntılı varlık ve ilişkiler.

## Model notları

- Şema ile ER çelişirse, isterler raporu ve `PROJECT.md` kararları esastır; ER
  buna göre güncellenir.
- Tüm zaman damgaları `TIMESTAMPTZ` (UTC), para alanları `NUMERIC(10,2)`'dir.
- `group_pickup_days` bileşik anahtarı `(group_id, weekday)`'dir.
- `memberships` içinde `(user_id, group_id)` benzersizdir. Roller
  `manager/producer/consumer`, durumlar `active/pending/rejected` olur.
- Hasat listesi ve sipariş miktarları tam sayıdır; kalan miktar satıldıkça 0'a
  inebilir (K-032).
- `orders` ile `delivery_codes` bire bir (0..1) ilişkilidir; kodlar düz metin
  saklanmaz.
- "Alınmadı" durumu ayrı bir sütun değildir; `pickup_deadline` ve
  `picked_up_at` üzerinden okuma anında hesaplanır.
- Ayrıntılı kurallar ve kararlar için [PROJECT.md](../../PROJECT.md) dosyasına
  bakın.
