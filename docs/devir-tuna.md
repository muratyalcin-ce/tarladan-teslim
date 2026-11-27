# Devir notu — Tuna
Tarih: 27.11.2026  Branch: tuna/frontend  Görev: [FE] Kayıt ve giriş ekranları
Bu oturumda biten:
- auth/register.html, auth/login.html, form stilleri, testler; base.html'de aria-current düzeltmesi.
- main.py'ye yalnızca GET /register ve GET /login eklendi; PROJECT.md'ye K-013, TODO.md'de madde [x].
Yarım kalan (dosya ve tam olarak nerede):
- Görevde yok. Butonlar bilerek type="button"; POST görevinde type="submit" + CSRF + tests/test_auth_pages.py güncellemesi.
Nasıl denedim, sonuç:
- test_auth_pages.py 7/7 geçti; ruff check ve format --check temiz.
- Tarayıcıda iki sayfa açıldı: 360px'te taşma yok, Tab sırası doğru, Enter adresi değiştirmiyor.
Bilinen sorunlar / denenip işe yaramayanlar:
- test_readyz çalıştırılmadı (laptopta Docker yok).
Sonraki oturumun ilk işi:
- [FE] KVKK aydınlatma sayfası + kayıt formunda bağlantısı
Açık soru (ekibe veya bana): Alan adları (display_name, email, password, password_confirm) Yunus'la teyit edilecek.
