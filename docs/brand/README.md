# Tarladan Teslim marka dosyaları

## Kaynak

`tarladan-logo-source.svg`, Inkscape ile hazırlanmış A4 kaynak dosyadır. Siteye
servis edilen dosyalar bu kaynaktan üretilir.

## Statik varlıklar

- `app/static/img/tarladan-logo-dark.svg`: koyu tema için özgün renkler.
- `app/static/img/tarladan-logo-light.svg`: açık tema için `#2f6f4f` metin ve
  `#5d6b63` çizgi rengi.

Metin, tarayıcıda font değişikliği olmaması için path'e dönüştürülmüştür.

## Yeniden üretim

```bash
inkscape docs/brand/tarladan-logo-source.svg \
  --export-area-drawing \
  --export-text-to-path \
  --export-plain-svg \
  --export-filename=app/static/img/tarladan-logo-dark.svg

sed 's/#ffeeaa/#2f6f4f/g; s/#e3dedb/#5d6b63/g' \
  app/static/img/tarladan-logo-dark.svg \
  > app/static/img/tarladan-logo-light.svg
```

`--export-area-drawing` A4 boş alanını kırpar. `--export-text-to-path` yazının
fonta bağlı kalmamasını sağlar.
