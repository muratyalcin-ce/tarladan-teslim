# Güvenlik kontrol listesi

Kaynak: İsterler Raporu Bölüm 5.2 (NFR-5.2.1–NFR-5.2.9), Fizibilite Raporu
Tablo 15 ve OWASP Top 10:2025 eşlemesi. Bu belge pilot öncesi güvenlik
incelemesi için kanıtları ve açık kalan elle doğrulamaları listeler.

## İsterler ve mevcut kanıtlar

| İster | Gereksinim | Mevcut kontrol / kanıt | Durum |
| --- | --- | --- | --- |
| NFR-5.2.1 | Oturum çerezi `HttpOnly`, `SameSite=Lax`, pilot ortamında `Secure` | `app/session.py`; `tests/test_login.py` çerez bayraklarını ve `SESSION_COOKIE_SECURE=true` davranışını doğrular. | Kod/test tamam; canlı `Set-Cookie` kontrolü pilot öncesi yapılmalı. |
| NFR-5.2.2 | Giriş, kayıt ve bildirimler yanıtlarında `Cache-Control: no-store` | `NO_STORE_HEADERS`; `test_login.py`, `test_register.py`, `test_notifications.py` ve diğer sayfa testleri. | Karşılandı. |
| NFR-5.2.3 | Her korumalı uç nokta için yetkili/yetkisiz/başkasının kaydı yetki testi | `app/permissions.py`; `tests/test_permissions.py`, `test_uc1_uc3_acceptance.py`, `test_groups_*.py`, `test_harvest_lists_*.py`, `test_orders_*.py`, `test_delivery*.py`, `test_pickup*.py`, `test_notifications.py`, `test_uncollected.py`. | Test matrisi gözden geçirilecek; eksik uç nokta bulunursa test eklenecek. |
| NFR-5.2.4 | Parametreli sorgu, otomatik şablon kaçışı | SQLAlchemy ORM; Jinja2 otomatik kaçış; kullanıcı girdisi doğrudan SQL'e eklenmiyor. | Kod incelemesi + bir XSS kaçış testi pilot öncesi doğrulanacak. |
| NFR-5.2.5 | TLS 1.2/1.3 | `nginx/prod.conf`: `ssl_protocols TLSv1.2 TLSv1.3;`; HTTP → HTTPS yönlendirmesi. | Canlıda TLS 1.1 bağlantı reddi denenmeli. |
| NFR-5.2.6 | Günlükte parola, parola özeti, oturum çerezi, CSRF, teslim kodu, kart verisi yok | Servis logları yalnız hata türü/eylem adı yazıyor; `test_code_not_logged` (teslim, teslim noktası), giriş/ödeme testleri. | Kod tamam; canlı günlük taraması pilot öncesi yapılmalı. |
| NFR-5.2.7 | Günlük yedek sunucu dışında; pilottan önce geri yükleme denemesi | `scripts/backup_db.sh`, `docs/yedekleme-ve-geri-yukleme.md`. | Sunucu zamanlaması, dış depolama ve geri yükleme denemesi bekliyor. |
| NFR-5.2.8 | Yalnız ad soyad, e-posta, parola özeti, üyelik, sipariş ve teknik kayıtlar | Şema `app/models/`; kayıt formu yalnız gerekli alanları toplar; KVKK metni `/kvkk`. | Karşılandı. |
| NFR-5.2.9 | Teknik kayıtlar en çok 30 gün; pilot verisi bitimden sonra 30 gün içinde silinir/anonimleştirilir | Saklama kuralları KVKK metninde; silme adımları `docs/pilot/veri-silme-runbook.md`. | Log rotasyonu ve pilot sonu silme işlemi pilot öncesi/sonrası yapılacak. |

## OWASP Top 10:2025 eşlemesi

| Kategori | Bu projedeki karşılık | Kontrol |
| --- | --- | --- |
| A01 Broken Access Control | Rol/üyelik her istekte veritabanından denetlenir; sahiplik kontrolleri; 403/404 ayrımı | `app/permissions.py`, yetki testleri, `test_error_responses.py` |
| A02 Security Misconfiguration | Açık yönetici arayüzü yok; hata sayfaları teknik ayrıntı göstermiyor; `server_tokens off`; HTTPS yönlendirmesi | `nginx/prod.conf`, `app/errors.py`, `test_error_responses.py`; HSTS K-026 gereği yorumda, sertifika doğrulandıktan sonra açılabilir |
| A03 Software Supply Chain Failures | Bağımlılık sürümleri `uv.lock` ile sabit; minimal Docker imajları; CI lint/test | `pyproject.toml`, `uv.lock`, `.github/workflows/ci.yml` |
| A04 Cryptographic Failures | Argon2 parola özeti; imzalı oturum çerezi; teslim kodu HMAC-SHA256 özeti; TLS 1.2/1.3 | `app/security.py`, `app/services/delivery.py`, `nginx/prod.conf`; canlı TLS testi bekliyor |
| A05 Injection | SQLAlchemy parametreli sorgular; Jinja2 otomatik kaçış; içerik filtresi | `app/services/*`, `tests/test_content_filter.py`; XSS kaçış testi eklenecek |
| A06 Insecure Design | 8 use-case kapsamı, rol sınırları, teslim kodu tek kullanım/kilit, KVKK veri minimizasyonu | `PROJECT.md`, kabul testleri; tasarım incelemesi |
| A07 Authentication Failures | Argon2, 5 hatalı girişte 15 dk kilit, 30 gün oturum, güvenli `next`, CSRF | `app/services/auth.py`, `tests/test_login.py`, `test_register.py`, `test_security.py` |
| A08 Software or Data Integrity Failures | Şema migration'ları Alembic ile; transaction bütünlüğü; stok eşzamanlılığı | `migrations/`, `test_orders_concurrency.py` |
| A09 Security Logging and Alerting Failures | Teknik hata logları sınırlı ve PII içermiyor; 30 gün saklama hedefi | Log rotasyonu/saklama süresi sunucuda yapılandırılmalı; canlı günlük taraması bekliyor |
| A10 Mishandling of Exceptional Conditions | Türkçe güvenli hata yanıtları; 500'de yığın izi yok; DB kesintisinde 503 | `app/errors.py`, `tests/test_error_responses.py`, `test_db_unavailable.py` |

## Pilot öncesi elle doğrulamalar

- [ ] Canlı alan adında `Set-Cookie` bayraklarını (`HttpOnly`, `Secure`,
      `SameSite=Lax`) kontrol et.
- [ ] TLS 1.2/1.3 dışındaki protokollerin reddedildiğini doğrula.
- [ ] `make test` ve CI sonuçlarını sakla; yetki test matrisini uç noktalarla
      karşılaştır.
- [ ] Ad soyad alanına `<script>alert(1)</script>` girip sayfada metin olarak
      göründüğünü doğrula.
- [ ] Sunucu günlüklerinde parola, oturum çerezi, teslim kodu ve kart verisi
      araması yap; log rotasyonunun 30 günü aşmadığını kontrol et.
- [ ] Yedek alma ve geri yükleme denemesini `docs/yedekleme-ve-geri-yukleme.md`
      adımlarıyla yap ve tarihini kaydet.
