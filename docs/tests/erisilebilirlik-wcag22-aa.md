# Erişilebilirlik kontrol listesi — WCAG 2.2 AA

Bu belge, İsterler Raporu Bölüm 3.1 ve NFR-5.3.1'deki erişilebilirlik kurallarının
Tarladan Teslim arayüzünde nasıl karşılandığını ve elle doğrulanması gereken
maddeleri izler. Hedef WCAG 2.2 AA'dır.

## Kapsam

Altı ana ekran ve ortak sayfalar:

- giriş / kayıt akışı,
- grup oluşturma, grup ayrıntıları, grup ayarları ve başvurular,
- hasat listesi oluşturma, kalem ekleme ve yayınlama,
- ön sipariş ve simüle ödeme,
- Siparişlerim, Teslim listesi, Toplama listesi ve bildirimler,
- Teslim noktası, Alınmayan Siparişler, kullanım kılavuzu ve KVKK metni.

## Kod ve statik kontroller

| Kural | Durum | Uygulama / not |
| --- | --- | --- |
| Her form alanının görünür etiketi var | Karşılandı | Bütün formlarda `<label for="...">`; yer tutucu etiket yerine kullanılmıyor. |
| Hatalı alanlar programa bağlı | Karşılandı | Alan hataları `aria-invalid="true"` ve `aria-describedby` ile bağlanıyor; hatalı alan çerçevesi kalınlaşıyor. Giriş formundaki genel hata da iki alana bağlandı. |
| HTMX sonuçları ekran okuyucuya duyuruluyor | Karşılandı | `#htmx-error` `role="alert"` ve `aria-live="assertive"`; teslim sonucu, bildirimler ve başarı/hata iletileri canlı bölgelerde. |
| Omurga bağlantısı ve üst sayfaya dönüş | Karşılandı | Her sayfada “İçeriğe geç”; üst düzey sayfalarda ve alt sayfalarda `Ana sayfaya dön` / üst sayfa bağlantısı başlıktan önce. |
| Tek ana eylem düğmesi | Karşılandı | Sayfa başına en fazla bir dolu birincil düğme; ikincil işlemler çerçeveli düğme/bağlantı. |
| Klavye odağı görünür | Karşılandı | Ortak `:focus-visible` kuralı bağlantı, düğme, özet, form alanı ve `tabindex` öğelerini kapsıyor; özel bileşenlerde aynı halka korunuyor. |
| Dokunma hedefleri ≥ 24×24 CSS px | Karşılandı | Düğmeler 2,25–2,75 rem yüksekliğinde; onay kutuları ve radyo düğmeleri 1,5 rem. Satır içi metin bağlantıları hariç. |
| Hata ve durum yalnız renkle verilmiyor | Karşılandı | Durum rozetleri metin + renk; hata/başarı iletileri metin ve ilgili `role` ile. |
| 360 px genişlikte yatay kaydırma yok | Elle doğrulanacak | `table-wrap` dar ekranda yalnız tabloyu kaydırıyor; gerçek cihaz/tarayıcı kontrolü bekliyor. |
| %200 yakınlaştırmada içerik kaybolmuyor | Elle doğrulanacak | Akış tabanlı düzen; tarayıcıda 200% yakınlaştırma kontrolü bekliyor. |
| Klavye sırası ve ekran okuyucu deneyimi | Elle doğrulanacak | Tab sırası, menü açma/kapatma ve canlı bölge okumaları tarayıcı + ekran okuyucuyla kontrol edilmeli. |

## Renk karşıtlığı (ölçülen)

Aşağıdaki oranlar CSS değişkenleri üzerinden hesaplandı; normal metin için hedef
en az 4,5:1, büyük metin için 3:1'dir.

| Ön plan / arka plan | Oran |
| --- | --- |
| Metin / yüzey (açık tema) | 15,99:1 |
| Soluk metin / yüzey (açık tema) | 5,60:1 |
| Soluk metin / zemin (açık tema) | 5,14:1 |
| Vurgu / yüzey (açık tema) | 5,99:1 |
| Metin / yüzey (koyu tema) | 13,28:1 |
| Soluk metin / yüzey (koyu tema) | 7,06:1 |
| Vurgu / yüzey (koyu tema) | 6,93:1 |

Açık ve koyu temadaki hata, uyarı ve başarı renkleri de 5:1 üzerindedir; nihai
kontrolde rozetlerin arka planları ve odak halkası ayrıca tarayıcı aracıyla
doğrulanmalıdır.

## Elle kontrol adımları (pilot öncesi)

1. 360 px genişlikte giriş, hasat listesi, sipariş, toplama ve teslim listesi
   sayfalarını aç; yatay kaydırma olmadığını kontrol et.
2. Aynı sayfaları tarayıcıda %200 yakınlaştırmayla aç; içerik ve düğmelerin
   kaybolmadığını kontrol et.
3. Yalnız klavyeyle (Tab / Shift+Tab / Enter / Space) giriş yap, menüyü aç,
   sipariş formunu doldur ve teslim kodunu gir; odak her adımda görünür mü?
4. Ekran okuyucuyla giriş hatasını, HTMX hata iletisini ve “Bölme açıldı.”
   sonucunu dinle; ilgili alanla birlikte okunuyor mu?
5. Açık ve koyu temada kontrast denetim aracını çalıştır; kalan ihlalleri bu
   belgeye not et ve düzelt.
