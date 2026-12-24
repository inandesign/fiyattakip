# Akıllı Sepet Android

WebView sarmalayıcı: `web/index.html` (D6 prototipi) uygulamanın içine gömülür, çevrimdışı açılır.

- Paket: `com.akillisepet.app`, minSdk 24, targetSdk/compileSdk 36 (Google Play şartı).
- Derleme: GitHub Actions > **Android derle** > Run workflow. Çıktı (artifact): `.aab` (Play'e yüklenir) ve `.apk` (telefona doğrudan kurulur).
- İmza: depo sırları `ANDROID_KEYSTORE_B64` (akillisepet.jks'nin base64 hali) ve `ANDROID_KEYSTORE_PASS`. Anahtar dosyası depoya konmaz.
- Web uygulamasını güncellemek: yeni `index-deneme6.html` dosyasını `web/index.html` olarak koy. `hazirla.sh` derlemede fontları ve zxing'i yerele çevirir.
- Her Play yüklemesinde `surum_kodu` bir öncekinden büyük olmalı (100, 101, ...).
