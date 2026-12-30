# Fiyat takip (Akıllı Sepet)

Bu depo, Akıllı Sepet uygulaması için market fiyatlarını **3 saatte bir** otomatik toplar; kaynaklar 4 gruba bölünmüştür ve her kaynak günde 2 kez taranır. Uygulama fiyatları buradan okur. Sunucu, ücret ya da şifre gerekmez; işi GitHub'ın ücretsiz "Actions" özelliği yapar.

## Nasıl çalışır

1. GitHub, saat gelince `.github/workflows/fiyat-topla.yml` dosyasındaki işi başlatır.
2. İş, `urunler.json` içindeki her ürünü `sehirler.json` içindeki her şehir için arar.
3. Bulunan fiyatlar `veri/fiyatlar.json` dosyasına, geçmiş fiyatlar `veri/gecmis.json` dosyasına yazılır.
4. Uygulama açılınca bu dosyayı okur; bulunan fiyatlar örnek fiyatların yerine geçer.
5. Kataloglar sekmesi için yalnız şu an geçerli (ve yakında başlayacak) broşür, BİM aktüel ve Instagram fırsatı ürünleri `veri/katalog-aktif.json` dosyasına yazılır. Süresi biten katalog bu dosyadan silinir ama fiyat geçmişi için `veri/katalog-arsiv/YYYY-AA.json` dosyasına taşınır. Tek günlük BİM aktüeli (bitiş tarihi yazmaz) 7 gün geçerli sayılır.

Fiyat kaynakları:
- **Market Fiyatı** (TÜBİTAK, marketfiyati.org.tr): A101, BİM, ŞOK, Migros, CarrefourSA, Tarım Kredi, Hakmar. Şehre yakın şubelerin fiyatı alınır.
- **akakce.com** (isteğe bağlı): ürüne akakce sayfa adresi yazılırsa Gratis, Watsons, Rossmann, Trendyol, Hepsiburada, Amazon, n11 gibi satıcıların fiyatı da alınır. Siteyi yormamak için ürünler arası 45 saniye beklenir.
- **tkkoop.com.tr haftalık kampanyalar**: Tarım Kredi Koop Market'in kendi kampanya sayfasındaki tüm ürünler. Fiyatlar yazı olduğu için yapay zekâ kotası harcamaz.
- **Marketlerin kendi siteleri**: Migros, ŞOK, Gratis, Rossmann, Watsons, Özdilekteyim, Hakmar Express, Migros Toptan, Bizim Toptan, Dermoeczanem, Yıltaş. Bir site o tur kapalıysa ya da sayfayı boş verirse son 3 günde okunan fiyat "eski" işaretiyle korunur. Tek siteyi denemek için: Actions > **Kesif** > siteler = `kaynak:w` (yalnız yazdırır, kaydetmez).
- **akakce.com broşürleri**: başka kaynaktan okunamayan marketlerin broşür ürünleri. Hangi marketlerin okunacağı `sehirler.json` içinde şehrin `akakce_brosur` listesindedir (şu an Düzce: Migros, Yunus Market, File, Hakmar). Yeni broşür bir kez okunur, 2 günde bir tazelenir. Denemek için: Actions > **Kesif** > siteler = `brosur` (yalnız yazdırır, kaydetmez).

## Elle çalıştırmak (ilk deneme için)

1. Depoda üstteki **Actions** sekmesine gir.
2. Soldan **Fiyat topla**'yı seç.
3. Sağdaki **Run workflow** düğmesine, sonra yeşil **Run workflow**'a bas.
4. Birkaç dakika sonra yeşil tik görürsen fiyatlar `veri/fiyatlar.json` dosyasına yazılmıştır. Kırmızı çarpı görürsen GitHub sana e-posta da gönderir; o zaman haber ver.

## Ürün eklemek

1. `urunler.json` dosyasını aç, sağ üstteki kalem simgesine bas.
2. Son ürünün `}` işaretinden sonra virgül koyup aynı biçimde yeni bir satır ekle, örneğin:

```json
{"id": "nescafe", "marka": "Nescafé", "ad": "Gold kahve", "boyut": "200 g", "kategori": "Gıda",
 "ara": "nescafe gold 200 g", "zorunlu": ["gold"], "akakce": "", "barkod": ""}
```

- `id`: kısa, Türkçe harfsiz, boşluksuz bir ad.
- `ara`: arama kelimeleri.
- `zorunlu`: bulunan üründe mutlaka geçmesi gereken kelimeler (yanlış ürünü elemek için). Türkçe harfsiz yaz.
- `boyut`: paket boyutu. Bulunan ürünün boyutu farklıysa o ürün alınmaz.
- `barkod`: biliyorsan yaz; en doğru eşleşme barkodla olur.
- `akakce`: istersen ürünün akakce.com sayfasının adresi.

3. Aşağıdaki **Commit changes** düğmesine bas. Bir sonraki toplamada ürün de taranır.

`veri/fiyatlar.json` içindeki `eslesmeler` bölümü, her ürün için hangi ürünün bulunduğunu gösterir. Yanlış ürün bulunmuşsa `zorunlu` kelimelerini artır.

## Şehir eklemek

`sehirler.json` dosyasına şehrin adını ve merkezinin enlem/boylamını ekle (Google Haritalar'da şehre sağ tıklayınca görünür).

## Saatler

Her turda bir kaynak grubu okunur; broşürler ve Instagram her turda okunur. Diğer grupların fiyatları kendi toplanma saatleriyle aynen kalır.

| Grup | Türkiye saati | Kaynaklar |
|---|---|---|
| 1 | 05:47 ve 17:47 | Market Fiyatı (A101, BİM, ŞOK, Migros, CarrefourSA, Tarım Kredi, Hakmar şubeleri) |
| 2 | 08:47 ve 20:47 | Gratis, Rossmann, Watsons, Dermoeczanem, akakçe |
| 3 | 11:47 ve 23:47 | Migros, ŞOK, Özdilekteyim, Hakmar Express |
| 4 | 14:47 ve 02:47 | Migros Toptan, Bizim Toptan, Yıltaş, uygulamadan eklenen siteler |

Gruplar `toplayici/gruplar.py` içinde, saatler `.github/workflows/fiyat-topla.yml` içindedir (GitHub saatleri UTC ile yazılır). GitHub işi 30 dakika ile 2 saat geç başlatabilir. "Run workflow" ile elle başlatınca `grup` boş bırakılırsa bütün kaynaklar taranır. Depoda 60 gün hiç değişiklik olmazsa GitHub zamanlanmış işi durdurur; fiyat dosyası her gün değiştiği için bu normalde olmaz.

## Kurallar

- Sitelerin robots kurallarına uyulur, istekler aralıklı yapılır, yalnız kişisel kullanım içindir.
- Satın alma yapılmaz; uygulama yalnız nereden ne alınacağını gösterir.
- Bu depoda şifre ya da gizli anahtar yoktur ve olmamalıdır.
