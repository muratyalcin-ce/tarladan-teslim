@PROJECT.md
@TODO.md

## Claude Code'a özel kurallar
- Birden fazla dosyaya dokunan işlerde önce plan sun ve onay bekle. Planda her değişikliğin nedenini ve gerekli bağımlılıkları ("X için Y de gerekli") ayrıca yaz.
- Her değişiklikten sonra 3-5 madde: hangi dosyalar değişti, neden, nasıl denerim.
- Kullanıcı HTMX ve Jinja2'de yeni. Yeni bir kalıp kullandığında 1-2 cümleyle açıkla.
- git push, merge, rebase, reset --hard komutlarını yalnızca kullanıcı açıkça isterse çalıştır.
- Yeni bir karar ortaya çıkarsa PROJECT.md'deki "Kararlar" bölümüne eklemeyi öner.
- "Bitti" demeden önce testleri çalıştır; test yoksa bunu söyle.
- Oturum sonunda istenirse docs/devir-tuna.md dosyasını güncelle.