// Akilli sepet - fotograftan urun tanima sunucusu (Cloudflare Worker)
//
// Ne yapar: Uygulama urun fotografini (ve varsa barkodu) gonderir. Bu sunucu
// fotografi Google Gemini'ye sorar ve marka, urun, cesit, miktar, birim,
// kategori bilgisini JSON olarak geri dondurur.
//
// Gizli ayarlar (Cloudflare panelinde Settings > Variables and Secrets):
//   GEMINI_API_KEY  (zorunlu, tur: Secret)  Google AI Studio anahtari
//   ERISIM_KODU     (istege bagli, Secret)  Doluysa uygulama bu kodu
//                   "X-Erisim-Kodu" basliginda gondermek zorunda.
//   GEMINI_MODEL    (istege bagli, Text)    Varsayilan: gemini-3.8-flash
//   GITHUB_TOKEN    (istege bagli, Secret)  Yalniz inandesign/fiyattakip deposuna
//                   "Contents: Read and write" izni olan GitHub anahtari. Doluysa
//                   POST /urun elle eklenen urunu fiyat takip listesine yazar.
//   GITHUB_DEPO     (istege bagli, Text)    Varsayilan: inandesign/fiyattakip
//   HESAPLAR        (istege bagli, KV baglantisi) Yonetici onayli kullanici hesaplari (/hesap/...).
//   FISLER          (istege bagli, KV baglantisi) Kasa fislerinin ozel yedegi (/fis). ERISIM_KODU da gerekir.
//   /urun icin ERISIM_KODU zorunludur (depoya yazma izni herkese acik olmasin).
//
// Istek:  POST /  {"foto":"data:image/jpeg;base64,...","barkod":"869..."|null}
// Yanit:  {"marka","urun","cesit","miktar","birim","kategori","barkod","guven","belirsiz":[]}
// Fiyat okuma: POST / {"foto":..., "mod":"fiyat"}  raf etiketi, ekran goruntusu (WhatsApp/Instagram), brosur parcasi
//         -> {"tur":"etiket"|"ekran"|"brosur"|"diger","market","baslangic","bitis","guven",
//             "urunler":[{"marka","urun","cesit","miktar","birim","fiyat","normal_fiyat","kosul"}]}
//         Fiyatlar yalniz goruntude yaziliysa doner; uygulama kullanici onayi olmadan kaydetmez.
// Fis okuma: POST / {"foto":..., "fotolar":[...en cok 8], "mod":"fis"}  kasa fisi / market faturasi
//         -> {"market","sube","tarih","saat","toplam","genel_indirim","guven","hesap":{"satir_toplami","fark","uyumlu"},
//             "satirlar":[{"ham","barkod","marka","urun","cesit","miktar","birim","kategori","tur":"urun"|"poset"|"diger",
//                          "tartili","adet","birim_fiyat","tutar","indirim","odenen"}]}
//         odenen = tutar - indirim (sunucu hesaplar). Kart, musteri adi, telefon gibi bilgiler okunmaz, fotograf saklanmaz.
// Kontrol: GET /  -> {"durum":"hazir","anahtar":true}  (anahtarin kendisini asla gostermez)
// Urun takibi: POST /urun {"id","marka","ad","cesit","miktar","birim","kategori","barkod"}
//              -> {"tamam":true,"id":...}   Silmek icin {"id":..., "sil":true}
// Simdi guncelle: POST /guncelle {"urunler":["id",...]} (bos/yok = tum urunler)
//              -> {"tamam":true,"kapsam":"sepet"|"tum","tahmini_dk":..}  30 dk'da en fazla 1 istek (429 + "sonraki")
//              Depoya istek/guncelle.json yazar; GitHub'daki "Fiyat topla" is akisi bu dosya degisince calisir.
// Kendi siteler: POST /site {"kod":"xyunus","ad":"Yunus","adres":"https://www.yunusonline.com"} (silmek: {"kod","sil":true})
//              -> siteler-kullanici.json'a yazar; toplayici her turda bu siteleri de okur. ERISIM_KODU zorunlu.
// Asistan:    POST /asistan {"sistem":"...","contents":[...Gemini contents...],"tools":[{functionDeclarations:[...]}]}
//              -> {"content":{role:"model",parts:[...]}, "model"}  Gemini'ye aracilik eder; anahtar sunucuda kalir.
//              Araclari (fiyat arama, sepet...) uygulama kendisi calistirir. ERISIM_KODU zorunlu.
// Market kesfi: POST /kesif {"sehir":"Kayseri"}
//              -> {"sehir","konum":[lat,lon]|null,"adaylar":[{"ad","adres","neden","dogrulama":{"durum":"online_satis"|"site_var"|"ulasilamadi",
//                   "baslik","sehir_geciyor","sepet_izi","fiyat_izi","site_haritasi"}}],"kaynaklar":[{"baslik","adres"}]}
//              Gemini Google aramasıyla o şehrin online satış yapan yerel marketlerini bulur, sonra her siteyi
//              sunucu kendisi açıp kontrol eder. Hiçbir şeyi kaydetmez; ekleme kullanıcı onayıyla /site ile yapılır. ERISIM_KODU zorunlu.
// Canli arama: POST /ara {"q":"finish quantum","sehir":"Düzce"}  (baska sehir icin "konum":[lat,lon] de verilebilir)
//              -> {"kaynak":"marketfiyati","sehir","zaman","sonuc":[{"mf_id","baslik","marka","miktar","marketler":{kod:{fiyat,sube,birim_fiyat,zaman}}}]}
//              Market Fiyatı (TÜBİTAK) aramasıdır: o şehrin yakın şubelerindeki raf fiyatları. Anahtar gerekmez;
//              ERISIM_KODU tanımlıysa onu ister. Sonuçlar 20 dk önbellekte tutulur.

const KATEGORILER = ['Gıda', 'Ev ve temizlik', 'Ağız ve diş bakımı', 'Saç ve kişisel bakım', 'Bebek bakımı', 'Diğer'];
const BIRIMLER = ['adet', 'g', 'kg', 'ml', 'L', 'rulo'];
const YEDEK_MODELLER = ['gemini-3.8-flash', 'gemini-3.6-flash', 'gemini-3.5-flash-lite'];
const EN_BUYUK_FOTO = 6 * 1024 * 1024; // base64 karakter
const GEMINI_ADRES = 'https://generativelanguage.googleapis.com/v1beta/models/';

const TALIMAT = `Bu fotoğraf Türkiye'de bir markette satılan bir ürün. Ambalajdaki yazılara bakarak ürünü tanı.
Sadece şu alanları içeren tek bir JSON nesnesi döndür, başka hiçbir şey yazma:
{"marka": string|null, "urun": string|null, "cesit": string|null, "miktar": number|null, "birim": string|null, "kategori": string, "barkod": string|null, "guven": number, "belirsiz": string[]}
Kurallar:
- marka: ambalajdaki marka adı, Türkçe karakterlerle (ör. "Kırlangıç", "Fairy").
- urun: ürünün kısa adı, markayı tekrar etme (ör. "Ayçiçek yağı", "Sıvı bulaşık deterjanı").
- cesit: koku, tat, tür veya seri (ör. "Limon", "Quantum", "Hassas diş"); yoksa null.
- miktar ve birim: ambalajdaki net miktar. birim yalnızca şunlardan biri: ${BIRIMLER.join(', ')}.
  Tablet, kapsül, yıkama, adet sayısı için "adet"; tuvalet kâğıdı/havlu için "rulo". Okunamıyorsa ikisi de null.
- kategori yalnızca şunlardan biri: ${KATEGORILER.join(', ')}.
- barkod: ambalajda okunabilen EAN barkod numarası; yoksa null.
- guven: 0 ile 1 arasında, tanımadan ne kadar emin olduğun.
- belirsiz: emin olmadığın alanların Türkçe adları (ör. ["miktar", "çeşit"]). Hepsi kesinse boş liste.
- Ürün görünmüyorsa veya fotoğraf bir ürün değilse tüm alanlar null, kategori "Diğer", guven 0.
Tahmin uydurma; okuyamadığın bilgiyi null bırak.`;

const TALIMAT_FIYAT = `Bu görüntü Türkiye'de bir marketle ilgili: raf fiyat etiketi, kampanya paylaşımının ekran görüntüsü (WhatsApp, Instagram) ya da broşür parçası olabilir.
Görüntüde FİYATI YAZILI olan her ürünü çıkar. Sadece şu JSON nesnesini döndür, başka hiçbir şey yazma:
{"tur": "etiket"|"ekran"|"brosur"|"diger", "market": string|null, "baslangic": "YYYY-AA-GG"|null, "bitis": "YYYY-AA-GG"|null, "guven": number,
 "urunler": [{"marka": string|null, "urun": string|null, "cesit": string|null, "miktar": number|null, "birim": string|null,
              "fiyat": number|null, "normal_fiyat": number|null, "kosul": string|null}]}
Kurallar:
- tur: tek ürünün raf etiketi ise "etiket", telefon ekran görüntüsü ise "ekran", broşür ise "brosur", hiçbiri değilse "diger".
- market: görüntüde yazan ya da logosundan açıkça anlaşılan market adı (ör. "Migros", "ŞOK", "Halkmar"); emin değilsen null.
- baslangic / bitis: kampanyanın geçerlilik tarihleri yazıyorsa. Yıl yazmıyorsa ${new Date().getFullYear()} kabul et. Yoksa null.
- fiyat: ürünün şu an ödenecek (indirimli/kampanyalı) fiyatı, TL, sayı olarak (ör. 129.9). Kuruş virgülle yazılmış olabilir.
- normal_fiyat: üstü çizili ya da "eski fiyat" olarak yazılan fiyat; yoksa null.
- kosul: "3 al 2 öde", "2. ürün %50", "Money kart ile", "1000 TL üzeri" gibi koşul varsa kısa ve aynen yaz; yoksa null.
- marka, urun, cesit, miktar, birim: ürün tanımadaki gibi. birim yalnızca şunlardan biri: ${BIRIMLER.join(', ')}.
- guven: 0 ile 1 arası. En fazla 20 ürün.
Fiyatı okuyamadığın ürünü yazma. Tahmin uydurma; okuyamadığın bilgiyi null bırak.`;

function sayiOku(x) {
  const n = typeof x === 'number' ? x : parseFloat(String(x ?? '').replace(/[^0-9,.]/g, '').replace(/\.(?=\d{3}(\D|$))/g, '').replace(',', '.'));
  return n > 0 && n < 1000000 ? Math.round(n * 100) / 100 : null;
}
const tarihOku = (x) => (typeof x === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(x) ? x : null);

function fiyatDuzenle(ham) {
  const d = ham && typeof ham === 'object' ? ham : {};
  const urunler = (Array.isArray(d.urunler) ? d.urunler : []).slice(0, 20).map((u) => {
    const t = duzenle(u, null);
    return { marka: t.marka, urun: t.urun, cesit: t.cesit, miktar: t.miktar, birim: t.birim,
      fiyat: sayiOku(u && u.fiyat), normal_fiyat: sayiOku(u && u.normal_fiyat), kosul: metin(u && u.kosul, 80) };
  }).filter((u) => u.fiyat != null && (u.marka || u.urun));
  let guven = Number(d.guven);
  if (!(guven >= 0 && guven <= 1)) guven = 0;
  return { tur: ['etiket', 'ekran', 'brosur'].includes(d.tur) ? d.tur : 'diger', market: metin(d.market, 40),
    baslangic: tarihOku(d.baslangic), bitis: tarihOku(d.bitis), guven: Math.round(guven * 100) / 100, urunler };
}

const TALIMAT_FIS = `Görüntü(ler) Türkiye'de TEK bir alışverişin kasa fişi ya da e-arşiv faturasıdır. Birden fazla görüntü varsa hepsi aynı fişe aittir:
ilki fişin tamamı olup sonrakiler yakın plan parçaları olabilir ya da uzun fiş parça parça çekilmiş olabilir. Parçalar üst üste biner; aynı satırı iki kez YAZMA.
Aynı ürünün fişte gerçekten ayrı ayrı basılmış satırları varsa her birini yaz. Sadece şu JSON nesnesini döndür, başka hiçbir şey yazma:
{"market": string|null, "sube": string|null, "tarih": "YYYY-AA-GG"|null, "saat": "SS:DD"|null, "toplam": number|null, "genel_indirim": number|null, "guven": number,
 "satirlar": [{"ham": string, "barkod": string|null, "marka": string|null, "urun": string|null, "cesit": string|null, "miktar": number|null, "birim": string|null,
               "kategori": string, "tur": "urun"|"poset"|"diger", "tartili": boolean, "adet": number, "birim_fiyat": number|null, "tutar": number, "indirim": number|null}]}
Fiş nasıl okunur:
- Tutarların başındaki "*" işareti sayıya dahil değildir. "*1.055,00" = 1055.00. "%1", "%10", "%20" KDV oranıdır, fiyat ya da indirim değildir.
- Tarih gün/ay/yıl yazılır: "11/12/2026" = 2026-12-11.
- Barkod (8-14 hane) ürün adının üstünde, altında ya da yanında ayrı satırda olabilir; ait olduğu ürüne yaz, ayrı ürün sayma.
- Adet satırı ("2 ST x *420,00 TL/ST", "3 AD X 45,50", "2 x 45,50") genelde ürün adının ÜSTÜNDEDİR ve altındaki ürüne aittir: adet 2, birim_fiyat 420, tutar 840. Yoksa adet 1.
- Tartılı üründe ("0,845 KG X 89,90") tartili true, adet kilogram miktarıdır (0.845), birim_fiyat kilo fiyatıdır.
- tutar: ürünün indirimden ÖNCEKİ satır toplamı (adet x birim_fiyat).
- Bir ürünün altındaki eksi tutarlı satır ("%60 İndirim *-504,00", "KAMPANYA İND.", "Kart indirimi") ayrı ürün DEĞİLDİR: tutarını artı sayı olarak o ürünün indirim alanına yaz. Birden fazlaysa topla.
- Fişin sonunda bir ürüne bağlı olmayan indirimi (kupon, puan, sepet indirimi) genel_indirim alanına yaz. "Toplam İndirim" gibi yalnız bilgi veren özet satırını genel_indirim'e YAZMA.
- toplam: ödenen genel toplam (TOPLAM). TOPKDV, ARA TOPLAM, nakit, kart ve para üstü satırları ürün değildir.
- İptal edilen satırı ve iptalini hiç yazma. Taşıma poşetinin tur'u "poset"; depozito, hizmet, teslimat ücreti "diger".
- ham: fişte yazan ürün adı, aynen (kısaltmayı açma).
- marka, urun, cesit: kısaltmayı yalnız açıkça anlaşılıyorsa aç (ör. "VEET KR.SPR HASSAS" -> marka "Veet", urun "Sprey tüy dökücü krem", cesit "Hassas"). Emin değilsen urun'e ham adı yaz, marka null.
- miktar, birim: TEK paketin net miktarı, yalnız fişte yazıyorsa ("300ML" -> 300, "ml"). birim yalnızca: ${BIRIMLER.join(', ')}. Yazmıyorsa null; tahmin etme.
- kategori yalnızca şunlardan biri: ${KATEGORILER.join(', ')}.
- market: fişteki marka adı (ör. "Gratis", "Migros", "BİM"); şirket unvanını değil bilinen adını yaz.
- Kart numarası, müşteri adı, telefon ve adres gibi kişisel bilgileri hiçbir alana yazma.
- guven: 0 ile 1 arası. En sonda kontrol et: tutarların toplamı eksi indirimler toplam'a eşit olmalı; değilse satırları yeniden oku. Okuyamadığını uydurma.`;
const EN_COK_FIS_SATIR = 150;
const EN_BUYUK_FIS = 14 * 1024 * 1024; // tum goruntuler, base64 karakter

// EAN/UPC kontrol hanesi: yanlis okunan barkod urune baglanmasin
function barkodGecerli(b) {
  if (!/^(\d{8}|\d{12,14})$/.test(b)) return false;
  let t = 0;
  for (let i = 0; i < b.length; i++) t += Number(b[b.length - 1 - i]) * (i % 2 ? 3 : 1);
  return t % 10 === 0;
}
function fisDuzenle(ham) {
  const d = ham && typeof ham === 'object' ? ham : {};
  const kurus = (n) => Math.round(n * 100) / 100;
  const satirlar = [];
  for (const u of (Array.isArray(d.satirlar) ? d.satirlar : []).slice(0, EN_COK_FIS_SATIR)) {
    if (!u || typeof u !== 'object') continue;
    const t = duzenle(u, null);
    const tartili = u.tartili === true;
    let adet = typeof u.adet === 'number' ? u.adet : parseFloat(String(u.adet ?? '').replace(',', '.'));
    if (!(adet > 0 && adet < 1000)) adet = 1;
    adet = tartili ? Math.round(adet * 1000) / 1000 : Math.max(1, Math.round(adet));
    let birimFiyat = sayiOku(u.birim_fiyat), tutar = sayiOku(u.tutar);
    if (tutar == null && birimFiyat != null) tutar = kurus(birimFiyat * adet);
    if (tutar == null) continue;
    if (birimFiyat == null) birimFiyat = kurus(tutar / adet);
    const indirim = Math.min(tutar, sayiOku(u.indirim) || 0);
    const hamAd = metin(u.ham, 60);
    if (!hamAd && !t.urun && !t.marka) continue;
    const barkod = String(u.barkod ?? '').replace(/\D/g, '');
    satirlar.push({ ham: hamAd || [t.marka, t.urun].filter(Boolean).join(' '), barkod: barkodGecerli(barkod) ? barkod : null,
      marka: t.marka, urun: t.urun, cesit: t.cesit, miktar: t.birim ? t.miktar : null, birim: t.birim, kategori: t.kategori,
      tur: ['poset', 'diger'].includes(u.tur) ? u.tur : 'urun', tartili, adet, birim_fiyat: birimFiyat, tutar, indirim, odenen: kurus(tutar - indirim) });
  }
  let guven = Number(d.guven);
  if (!(guven >= 0 && guven <= 1)) guven = 0;
  const toplam = sayiOku(d.toplam), genel = sayiOku(d.genel_indirim) || 0;
  const satirToplami = kurus(satirlar.reduce((a, x) => a + x.odenen, 0) - genel);
  const fark = toplam == null ? null : kurus(toplam - satirToplami);
  return { market: metin(d.market, 40), sube: metin(d.sube, 40), tarih: tarihOku(d.tarih), saat: /^\d{2}:\d{2}$/.test(d.saat || '') ? d.saat : null,
    toplam, genel_indirim: genel, guven: Math.round(guven * 100) / 100, satirlar,
    hesap: { satir_toplami: satirToplami, fark, uyumlu: fark != null && Math.abs(fark) <= 0.05 } };
}

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type, X-Erisim-Kodu, Authorization',
  'Access-Control-Max-Age': '86400',
};

function yanit(veri, durum = 200) {
  return new Response(JSON.stringify(veri), {
    status: durum,
    headers: { 'Content-Type': 'application/json; charset=utf-8', ...CORS },
  });
}

function hata(mesaj, durum) {
  return yanit({ hata: mesaj }, durum);
}

function metin(x, uzunluk = 60) {
  if (typeof x !== 'string') return null;
  const t = x.replace(/\s+/g, ' ').trim().slice(0, uzunluk);
  return t || null;
}

function birimDuzelt(b) {
  if (typeof b !== 'string') return null;
  const k = b.trim().toLocaleLowerCase('tr');
  const es = { adet: 'adet', ad: 'adet', tablet: 'adet', kapsül: 'adet', kapsul: 'adet', yıkama: 'adet', yikama: 'adet',
    g: 'g', gr: 'g', gram: 'g', kg: 'kg', ml: 'ml', l: 'L', lt: 'L', litre: 'L', rulo: 'rulo' };
  return es[k] || null;
}

// Gemini'nin cevabini uygulamanin bekledigi bicime getirir
function duzenle(ham, barkodGelen) {
  const d = ham && typeof ham === 'object' ? ham : {};
  let miktar = typeof d.miktar === 'number' ? d.miktar : parseFloat(String(d.miktar ?? '').replace(',', '.'));
  if (!(miktar > 0 && miktar < 100000)) miktar = null;
  let birim = birimDuzelt(d.birim);
  if (miktar === null) birim = null;
  const kategori = KATEGORILER.includes(d.kategori) ? d.kategori : 'Diğer';
  let barkod = typeof d.barkod === 'string' || typeof d.barkod === 'number' ? String(d.barkod).replace(/\D/g, '') : '';
  if (!/^\d{8,14}$/.test(barkod)) barkod = null;
  if (barkodGelen) barkod = barkodGelen;
  let guven = Number(d.guven);
  if (!(guven >= 0 && guven <= 1)) guven = 0;
  const belirsiz = Array.isArray(d.belirsiz) ? d.belirsiz.map((x) => metin(x, 20)).filter(Boolean).slice(0, 6) : [];
  return {
    marka: metin(d.marka, 40),
    urun: metin(d.urun),
    cesit: metin(d.cesit, 40),
    miktar,
    birim,
    kategori,
    barkod,
    guven: Math.round(guven * 100) / 100,
    belirsiz,
  };
}

function jsonCikar(t) {
  if (typeof t !== 'string') return null;
  const s = t.replace(/^```(?:json)?\s*/i, '').replace(/```\s*$/, '').trim();
  try { return JSON.parse(s); } catch (e) { /* asagida dene */ }
  const a = s.indexOf('{'), b = s.lastIndexOf('}');
  if (a >= 0 && b > a) { try { return JSON.parse(s.slice(a, b + 1)); } catch (e) { /* yok */ } }
  return null;
}

async function geminiSor(env, mime, veri, barkod, talimat, ekFotolar = []) {
  const ilk = metin(env.GEMINI_MODEL, 60);
  const modeller = [...new Set([ilk, ...YEDEK_MODELLER].filter(Boolean))];
  const ek = barkod ? `\nUygulama bu barkodu okudu: ${barkod}. Ambalajla çelişmiyorsa bunu kullan.` : '';
  const govde = JSON.stringify({
    contents: [{ role: 'user', parts: [{ inline_data: { mime_type: mime, data: veri } }, ...ekFotolar.map((f) => ({ inline_data: { mime_type: f[1], data: f[2] } })), { text: (talimat || TALIMAT) + ek }] }],
    generationConfig: { temperature: 0.1, responseMimeType: 'application/json' },
  });
  let sonHata = 'bilinmiyor';
  for (const model of modeller) {
    const r = await fetch(GEMINI_ADRES + encodeURIComponent(model) + ':generateContent', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'x-goog-api-key': env.GEMINI_API_KEY },
      body: govde,
    });
    if (r.ok) {
      const j = await r.json();
      const parca = j?.candidates?.[0]?.content?.parts || [];
      const yazi = parca.filter((p) => typeof p.text === 'string' && !p.thought).map((p) => p.text).join('');
      const sonuc = jsonCikar(yazi);
      if (sonuc) return { sonuc, model };
      sonHata = 'model okunabilir cevap vermedi';
      continue;
    }
    // Anahtar hatali/yetkisiz ise diger modelleri denemenin anlami yok
    if (r.status === 400 || r.status === 401 || r.status === 403) {
      const t = await r.text();
      if (/API_KEY|api key|PERMISSION_DENIED|UNAUTHENTICATED/i.test(t)) return { anahtarHatasi: true };
      sonHata = 'Gemini isteği reddetti (' + r.status + ')';
      continue;
    }
    sonHata = r.status === 429 ? 'Gemini günlük/dakikalık ücretsiz kotası doldu' : 'Gemini hatası (' + r.status + ')';
  }
  return { hata: sonHata };
}

// ---------------- Asistan (Gemini aracligi) ----------------
const ASISTAN_EN_BUYUK = 300000;
async function asistan(env, girdi) {
  const contents = Array.isArray(girdi?.contents) ? girdi.contents.slice(-40) : [];
  if (!contents.length) return hata('Mesaj yok', 400);
  const govde = { contents, generationConfig: { temperature: 0.3, maxOutputTokens: 2048 } };
  if (typeof girdi.sistem === 'string' && girdi.sistem) govde.systemInstruction = { parts: [{ text: girdi.sistem.slice(0, 12000) }] };
  if (Array.isArray(girdi.tools) && girdi.tools.length) govde.tools = girdi.tools.slice(0, 2);
  const ilk = metin(env.GEMINI_MODEL, 60);
  const modeller = [...new Set([ilk, ...YEDEK_MODELLER].filter(Boolean))];
  let sonHata = 'bilinmiyor';
  const bas = Date.now();
  for (const model of modeller) {
    if (Date.now() - bas > 50000) break; // uygulama en fazla ~100 sn bekler
    // Gemini 3 modelleri varsayilan olarak uzun "dusunur"; arac cagiran sohbet icin dusuk tutulur (gecikme).
    const dusukDusun = /^gemini-3/.test(model);
    const istek = (dusun) => fetch(GEMINI_ADRES + encodeURIComponent(model) + ':generateContent', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'x-goog-api-key': env.GEMINI_API_KEY },
      body: JSON.stringify(dusun ? { ...govde, generationConfig: { ...govde.generationConfig, thinkingConfig: { thinkingLevel: 'low' } } } : govde),
      signal: AbortSignal.timeout(45000),
    });
    let r;
    try {
      r = await istek(dusukDusun);
      if (dusukDusun && r.status === 400) {
        const t0 = await r.clone().text();
        if (/thinking/i.test(t0)) r = await istek(false);
      }
    } catch (e) {
      sonHata = e && (e.name === 'TimeoutError' || e.name === 'AbortError') ? 'Gemini 45 sn içinde cevap vermedi' : 'Gemini’ye bağlanılamadı';
      continue;
    }
    if (r.ok) {
      const j = await r.json();
      const content = j?.candidates?.[0]?.content;
      if (content && Array.isArray(content.parts) && content.parts.length) return yanit({ content: { role: 'model', parts: content.parts }, model });
      sonHata = 'model boş cevap verdi' + (j?.candidates?.[0]?.finishReason ? ' (' + j.candidates[0].finishReason + ')' : '');
      continue;
    }
    const t = await r.text();
    if ((r.status === 400 || r.status === 401 || r.status === 403) && /API_KEY|api key|PERMISSION_DENIED|UNAUTHENTICATED/i.test(t)) return hata('Gemini anahtarı geçersiz ya da yetkisiz', 502);
    sonHata = r.status === 429 ? 'Gemini ücretsiz kotası doldu, biraz sonra dene' : 'Gemini hatası (' + r.status + ')';
    if (r.status === 400) break; // istek bicimi hatali: diger modeller de reddeder
  }
  return hata(sonHata, 502);
}

// ---------------- Elle eklenen urunleri fiyat takip listesine yazma ----------------
const URUN_DOSYASI = 'urunler-kullanici.json';
const EN_COK_URUN = 300;

function b64Yaz(metin) {
  const baytlar = new TextEncoder().encode(metin);
  let ikili = '';
  for (let i = 0; i < baytlar.length; i += 0x8000) ikili += String.fromCharCode(...baytlar.subarray(i, i + 0x8000));
  return btoa(ikili);
}
function b64Oku(b64) {
  const ikili = atob(b64.replace(/\s/g, ''));
  return new TextDecoder().decode(Uint8Array.from(ikili, (c) => c.charCodeAt(0)));
}

function urunDuzenle(d) {
  const id = String(d?.id || '').trim();
  if (!/^[A-Za-z0-9_~.-]{1,60}$/.test(id)) return { hata: 'Geçersiz ürün kimliği' };
  if (d?.sil === true) return { id, sil: true };
  const ad = metin(d.ad, 60);
  if (!ad) return { hata: 'Ürün adı gerekli' };
  const marka = metin(d.marka, 40) || ad.split(' ')[0];
  let miktar = typeof d.miktar === 'number' ? d.miktar : parseFloat(String(d.miktar ?? '').replace(',', '.'));
  if (!(miktar > 0 && miktar < 100000)) miktar = null;
  const birim = miktar ? birimDuzelt(d.birim) : null;
  let barkod = String(d.barkod || '').replace(/\D/g, '');
  if (!/^\d{8,14}$/.test(barkod)) barkod = '';
  const grp = /^[A-Za-z0-9_~.-]{1,60}$/.test(String(d.grp || '')) ? String(d.grp) : '';
  const u = { id, marka, ad, cesit: metin(d.cesit, 40) || '', kategori: KATEGORILER.includes(d.kategori) ? d.kategori : 'Diğer', barkod, grp };
  if (/^[A-Za-z0-9]{1,24}$/.test(String(d.mf_id || ''))) u.mf_id = String(d.mf_id); // canli aramadan gelen urun: toplayici bu kimlikle sabitler
  if (miktar && birim) { u.miktar = miktar; u.birim = birim; u.boyut = String(miktar).replace('.', ',') + ' ' + birim; }
  u.ara = [marka, ad, u.cesit].filter(Boolean).join(' ');
  u.tur = ad;
  u.zorunlu = [];
  u.boyut_kesin = false;
  u.akakce = '';
  u.eklenme = new Date().toISOString().slice(0, 10);
  return { id, urun: u };
}

async function githubIstek(env, yol, secenek = {}) {
  const depo = metin(env.GITHUB_DEPO, 100) || 'inandesign/fiyattakip';
  return fetch(`https://api.github.com/repos/${depo}/contents/${yol}`, {
    ...secenek,
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'akilli-sepet-worker',
      ...(secenek.body ? { 'Content-Type': 'application/json' } : {}),
    },
  });
}

async function urunKaydet(env, girdi) {
  const d = urunDuzenle(girdi);
  if (d.hata) return hata(d.hata, 400);
  for (let deneme = 0; deneme < 3; deneme++) {
    const r = await githubIstek(env, URUN_DOSYASI);
    let veri = { _aciklama: 'Uygulamada elle eklenen ürünler.', urunler: [] }, sha;
    if (r.ok) {
      const j = await r.json();
      sha = j.sha;
      try { veri = JSON.parse(b64Oku(j.content)); } catch (e) { return hata('Depodaki ürün dosyası bozuk', 500); }
      if (!Array.isArray(veri.urunler)) veri.urunler = [];
    } else if (r.status === 401 || r.status === 403) {
      return hata('GitHub anahtarı geçersiz ya da yetkisiz', 502);
    } else if (r.status !== 404) {
      return hata('GitHub hatası (' + r.status + ')', 502);
    }
    const i = veri.urunler.findIndex((u) => u && u.id === d.id);
    if (d.sil) {
      if (i < 0) return yanit({ tamam: true, id: d.id, degisiklik: false });
      veri.urunler.splice(i, 1);
    } else {
      if (i >= 0) {
        const eski = veri.urunler[i];
        // Elle duzeltilmis arama ayarlarini koru
        for (const k of ['ara', 'zorunlu', 'boyut_kesin', 'akakce', 'mf_id', 'tur', 'eklenme']) if (eski[k] !== undefined && eski[k] !== '') d.urun[k] = eski[k];
        veri.urunler[i] = d.urun;
      } else {
        if (veri.urunler.length >= EN_COK_URUN) return hata('Takip listesi dolu (' + EN_COK_URUN + ' ürün)', 409);
        veri.urunler.push(d.urun);
      }
    }
    const metinJson = '{\n "_aciklama": ' + JSON.stringify(veri._aciklama || '') + ',\n "urunler": [\n' +
      veri.urunler.map((u) => '  ' + JSON.stringify(u)).join(',\n') + '\n ]\n}\n';
    const p = await githubIstek(env, URUN_DOSYASI, {
      method: 'PUT',
      body: JSON.stringify({
        message: (d.sil ? 'Takipten çıkar: ' : 'Takibe ekle: ') + d.id,
        content: b64Yaz(metinJson),
        ...(sha ? { sha } : {}),
      }),
    });
    if (p.ok) return yanit({ tamam: true, id: d.id, sil: !!d.sil });
    if (p.status === 409 || p.status === 422) continue; // ayni anda baska yazma oldu, tekrar dene
    return hata('GitHub yazma hatası (' + p.status + ')', 502);
  }
  return hata('Ürün listesi şu an güncellenemedi, sonra tekrar dene', 503);
}

const SITE_DOSYASI = 'siteler-kullanici.json';
const EN_COK_SITE = 20;
async function siteKaydet(env, d) {
  const kod = String(d?.kod || '');
  if (!/^x[a-z0-9]{1,12}$/.test(kod)) return hata('Geçersiz site kodu', 400);
  let alan = '';
  if (!d.sil) {
    alan = String(d.adres || '').trim().replace(/^https?:\/\//i, '').split('/')[0].toLowerCase();
    if (!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(alan)) return hata('Geçersiz site adresi', 400);
  }
  for (let deneme = 0; deneme < 3; deneme++) {
    const r = await githubIstek(env, SITE_DOSYASI);
    let veri = { _aciklama: 'Uygulamanın Ayarlar menüsünden eklenen, fiyatı kontrol edilecek siteler.', siteler: [] }, sha;
    if (r.ok) {
      const j = await r.json(); sha = j.sha;
      try { veri = JSON.parse(b64Oku(j.content)); } catch (e) { return hata('Depodaki site dosyası bozuk', 500); }
      if (!Array.isArray(veri.siteler)) veri.siteler = [];
    } else if (r.status === 401 || r.status === 403) return hata('GitHub anahtarı geçersiz ya da yetkisiz', 502);
    else if (r.status !== 404) return hata('GitHub hatası (' + r.status + ')', 502);
    const i = veri.siteler.findIndex((x) => x && x.kod === kod);
    if (d.sil) { if (i < 0) return yanit({ tamam: true, kod, degisiklik: false }); veri.siteler.splice(i, 1); }
    else {
      const kayit = { kod, ad: metin(d.ad, 40) || alan, adres: 'https://' + alan, eklenme: new Date().toISOString().slice(0, 10) };
      if (i >= 0) veri.siteler[i] = Object.assign(veri.siteler[i], kayit, { eklenme: veri.siteler[i].eklenme || kayit.eklenme });
      else { if (veri.siteler.length >= EN_COK_SITE) return hata('Site listesi dolu (' + EN_COK_SITE + ')', 409); veri.siteler.push(kayit); }
    }
    const metinJson = '{\n "_aciklama": ' + JSON.stringify(veri._aciklama || '') + ',\n "siteler": [\n' + veri.siteler.map((x) => '  ' + JSON.stringify(x)).join(',\n') + '\n ]\n}\n';
    const p = await githubIstek(env, SITE_DOSYASI, { method: 'PUT', body: JSON.stringify({ message: (d.sil ? 'Site çıkar: ' : 'Site ekle: ') + kod, content: b64Yaz(metinJson), ...(sha ? { sha } : {}) }) });
    if (p.ok) return yanit({ tamam: true, kod, sil: !!d.sil });
    if (p.status === 409 || p.status === 422) continue;
    return hata('GitHub yazma hatası (' + p.status + ')', 502);
  }
  return hata('Site listesi şu an güncellenemedi, sonra tekrar dene', 503);
}

// ---------------- Sehirdeki yerel online marketleri bulma ----------------
const ULUSAL_ZINCIR = /a101|bim\.com|bim\b|sokmarket|migros|carrefour|hakmar|tarimkredi|tkkoop|file\.com|trendyol|hepsiburada|amazon|n11|getir|yemeksepeti|istegelsin|cimri|akakce|aktuel|katalog|brosur|sikayetvar|google|facebook|instagram|wikipedia|youtube/i;
const KESIF_TALIMAT = (sehir) => `Türkiye'nin ${sehir} ilinde kurulmuş, yalnız o ilde ya da o bölgede şubesi olan YEREL süpermarket ve market zincirlerini Google'da ara.
Yalnız kendi web sitesinden ya da kendi uygulamasından ONLİNE SİPARİŞ alanları (sepet, eve teslim) listele.
A101, BİM, ŞOK, Migros, CarrefourSA, Hakmar, Tarım Kredi, File gibi ulusal zincirleri, Getir/Trendyol/Yemeksepeti gibi aracı platformları, broşür ve haber sitelerini LİSTELEME.
Alan adını yalnız arama sonuçlarında gördüysen yaz; tahmin etme, uydurma. Emin değilsen o marketi yazma.
Ayrıca ${sehir} il merkezinin yaklaşık enlem ve boylamını yaz.
Yalnız şu JSON'u döndür, başka metin yazma:
{"konum":[enlem,boylam],"marketler":[{"ad":"Market adı","adres":"https://alanadi.com.tr","neden":"online sipariş aldığını gösteren kısa kanıt"}]}`;

async function siteYokla(adres, sehir) {
  const sonuc = { durum: 'ulasilamadi' };
  const al = async (u, ms) => {
    const c = new AbortController(); const t = setTimeout(() => c.abort(), ms);
    try { return await fetch(u, { redirect: 'follow', signal: c.signal, headers: { 'User-Agent': 'Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36', 'Accept-Language': 'tr-TR,tr' } }); }
    finally { clearTimeout(t); }
  };
  try {
    const r = await al(adres, 8000);
    sonuc.http = r.status; sonuc.son_adres = r.url;
    if (!r.ok) { sonuc.neden = 'site ' + r.status + ' döndü'; return sonuc; }
    const html = (await r.text()).slice(0, 600000);
    const kucuk = html.toLocaleLowerCase('tr');
    const bas = /<title[^>]*>([\s\S]*?)<\/title>/i.exec(html);
    sonuc.baslik = bas ? bas[1].replace(/\s+/g, ' ').trim().slice(0, 100) : '';
    sonuc.sepet_izi = /sepete ekle|sepetim|sepete git|add[-_ ]?to[-_ ]?cart|\/sepet|\/cart|woocommerce|ikas|ticimax|ideasoft|t-soft|shopify/.test(kucuk);
    sonuc.fiyat_izi = /\d[\d.]*,\d{2}\s*(tl|₺)|₺\s*\d|"price"\s*:/.test(kucuk);
    sonuc.sehir_geciyor = kucuk.includes(String(sehir).toLocaleLowerCase('tr'));
    sonuc.durum = sonuc.sepet_izi && sonuc.fiyat_izi ? 'online_satis' : 'site_var';
    if (sonuc.durum === 'site_var') sonuc.neden = 'sayfada sepet ya da fiyat izi yok';
  } catch (e) { sonuc.neden = e && e.name === 'AbortError' ? 'zaman aşımı (site sunucu bölgemizi engelliyor olabilir)' : 'bağlanılamadı'; return sonuc; }
  try {
    const kok = new URL(sonuc.son_adres || adres).origin;
    const rb = await al(kok + '/robots.txt', 5000);
    if (rb.ok) sonuc.site_haritasi = /^\s*sitemap\s*:/im.test(await rb.text());
  } catch (e) { /* onemsiz */ }
  return sonuc;
}

async function marketKesfet(env, girdi) {
  const sehir = metin(girdi?.sehir, 30);
  if (!sehir || !/^[\p{L} .'-]+$/u.test(sehir)) return hata('Şehir adı geçersiz', 400);
  const ilk = metin(env.GEMINI_MODEL, 60);
  const modeller = [...new Set([ilk, ...YEDEK_MODELLER].filter(Boolean))];
  let j = null, sonHata = 'bilinmiyor';
  for (const model of modeller) {
    const r = await fetch(GEMINI_ADRES + encodeURIComponent(model) + ':generateContent', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'x-goog-api-key': env.GEMINI_API_KEY },
      body: JSON.stringify({ contents: [{ role: 'user', parts: [{ text: KESIF_TALIMAT(sehir) }] }], tools: [{ google_search: {} }], generationConfig: { temperature: 0.1 } }),
    });
    if (r.ok) { j = await r.json(); break; }
    const t = await r.text();
    if ((r.status === 400 || r.status === 401 || r.status === 403) && /API_KEY|api key|PERMISSION_DENIED|UNAUTHENTICATED/i.test(t)) return hata('Gemini anahtarı geçersiz ya da yetkisiz', 502);
    sonHata = r.status === 429 ? 'Gemini ücretsiz kotası doldu, biraz sonra dene' : 'Gemini hatası (' + r.status + ')';
  }
  if (!j) return hata(sonHata, 502);
  const aday = j?.candidates?.[0];
  const yazi = (aday?.content?.parts || []).filter((p) => typeof p.text === 'string' && !p.thought).map((p) => p.text).join('');
  const veri = jsonCikar(yazi) || {};
  const kaynaklar = (aday?.groundingMetadata?.groundingChunks || []).map((c) => c && c.web).filter(Boolean)
    .map((w) => ({ baslik: metin(w.title, 80), adres: String(w.uri || '').slice(0, 300) })).slice(0, 10);
  let konum = Array.isArray(veri.konum) ? veri.konum.map(Number) : null;
  if (!konum || !(konum[0] > 35.8 && konum[0] < 42.2 && konum[1] > 25.6 && konum[1] < 44.9)) konum = null;
  const gor = new Set();
  const adaylar = [];
  for (const m of Array.isArray(veri.marketler) ? veri.marketler : []) {
    const alan = String(m?.adres || '').trim().replace(/^https?:\/\//i, '').split('/')[0].toLowerCase().replace(/^www\./, '');
    if (!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(alan) || ULUSAL_ZINCIR.test(alan) || gor.has(alan)) continue;
    gor.add(alan);
    adaylar.push({ ad: metin(m.ad, 40) || alan, adres: 'https://' + alan, neden: metin(m.neden, 160) });
    if (adaylar.length >= 6) break;
  }
  await Promise.all(adaylar.map(async (a) => { a.dogrulama = await siteYokla(a.adres, sehir); }));
  return yanit({ sehir, konum, adaylar, kaynaklar, not: 'Adaylar Google aramasından; dogrulama alanı sunucunun siteyi kendisi açarak baktığı sonuçtur.' });
}

const ISTEK_DOSYASI = 'istek/guncelle.json';
const GUNCELLE_ARALIK_DK = 30;

async function guncelleIste(env, girdi) {
  const urunler = (Array.isArray(girdi?.urunler) ? girdi.urunler : [])
    .map((x) => String(x || '').trim()).filter((x) => /^[a-zA-Z0-9_~.-]{1,60}$/.test(x)).slice(0, 60);
  const r = await githubIstek(env, ISTEK_DOSYASI);
  let sha, onceki = null;
  if (r.ok) {
    const j = await r.json();
    sha = j.sha;
    try { onceki = JSON.parse(b64Oku(j.content)); } catch (e) { onceki = null; }
  } else if (r.status === 401 || r.status === 403) {
    return hata('GitHub anahtarı geçersiz ya da yetkisiz', 502);
  } else if (r.status !== 404) {
    return hata('GitHub hatası (' + r.status + ')', 502);
  }
  const simdi = Date.now();
  const son = onceki?.zaman ? Date.parse(onceki.zaman) : 0;
  if (son && simdi - son < GUNCELLE_ARALIK_DK * 60e3) {
    const sonraki = new Date(son + GUNCELLE_ARALIK_DK * 60e3).toISOString();
    return yanit({ hata: `Son güncelleme isteği ${Math.ceil((simdi - son) / 60e3)} dk önce yapıldı; ${GUNCELLE_ARALIK_DK} dakikada bir istenebilir.`, sonraki }, 429);
  }
  const veri = { zaman: new Date(simdi).toISOString(), urunler, kaynak: 'uygulama' };
  const p = await githubIstek(env, ISTEK_DOSYASI, {
    method: 'PUT',
    body: JSON.stringify({
      message: 'Fiyat güncelleme isteği' + (urunler.length ? ` (${urunler.length} ürün)` : ' (tüm ürünler)'),
      content: b64Yaz(JSON.stringify(veri, null, 1) + '\n'),
      ...(sha ? { sha } : {}),
    }),
  });
  if (!p.ok) return hata('GitHub yazma hatası (' + p.status + ')', 502);
  return yanit({ tamam: true, kapsam: urunler.length ? 'sepet' : 'tum', urun_sayisi: urunler.length,
    tahmini_dk: urunler.length ? 15 : 60, zaman: veri.zaman });
}

// ---------------- Canli arama (Market Fiyati) ----------------
const MF_API = 'https://api.marketfiyati.org.tr/api/v2';
const SEHIR_KONUM = { 'Düzce': [40.8438, 31.1565], 'Ankara': [39.9208, 32.8541], 'Sivas': [39.7505, 37.015], 'Malatya': [38.3552, 38.3095] };
const MARKET_KODU = [['a101', 'a'], ['bim', 'b'], ['sok', 's'], ['migros', 'm'], ['carrefour', 'c'], ['tarim', 't'], ['tkk', 't'], ['hakmar', 'k'],
  ['gratis', 'g'], ['watsons', 'w'], ['rossmann', 'r'], ['ozdilek', 'o'], ['file', 'f'], ['yunus', 'y'], ['bizim', 'bt'], ['halkmar', 'h'], ['duzpas', 'd']];
const SUBE_ONBELLEK = new Map(); // sehir -> {t, ids}

function sadeMetin(s) {
  return String(s || '').toLocaleLowerCase('tr').replace(/[çğıöşü]/g, (c) => ({ ç: 'c', ğ: 'g', ı: 'i', ö: 'o', ş: 's', ü: 'u' }[c])).replace(/[^a-z0-9]+/g, '');
}
function marketKodu(ad) {
  const a = sadeMetin(ad);
  for (const [k, kod] of MARKET_KODU) if (a.includes(k)) return kod;
  return 'x:' + String(ad || '?').trim().slice(0, 30);
}
async function mfIstek(yol, govde) {
  const r = await fetch(MF_API + yol, {
    method: 'POST', body: JSON.stringify(govde), signal: AbortSignal.timeout(15000),
    headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'User-Agent': 'AkilliSepet/1.0 (kisisel kullanim)', 'Accept-Language': 'tr-TR' },
  });
  if (!r.ok) throw new Error('Market Fiyatı ' + r.status);
  return r.json();
}
async function subeler(sehir, lat, lon) {
  const o = SUBE_ONBELLEK.get(sehir + lat + ',' + lon);
  if (o && Date.now() - o.t < 6 * 3600e3) return o.ids;
  const y = await mfIstek('/nearest', { latitude: lat, longitude: lon, distance: 15 });
  const liste = Array.isArray(y) ? y : (y && y.content) || [];
  const ids = liste.filter((d) => d && d.id).map((d) => d.id);
  SUBE_ONBELLEK.set(sehir + lat + ',' + lon, { t: Date.now(), ids });
  return ids;
}
async function canliAra(girdi, ctx) {
  const q = metin(girdi?.q, 80);
  if (!q || q.length < 2) return hata('En az 2 harf yaz', 400);
  const k = Array.isArray(girdi?.konum) ? girdi.konum.map(Number) : null;
  const ozel = k && k[0] > 35.8 && k[0] < 42.2 && k[1] > 25.6 && k[1] < 44.9 ? [Math.round(k[0] * 1e4) / 1e4, Math.round(k[1] * 1e4) / 1e4] : null;
  const sehir = ozel ? (metin(girdi?.sehir, 30) || 'konum') : SEHIR_KONUM[girdi?.sehir] ? girdi.sehir : 'Düzce';
  const [lat, lon] = ozel || SEHIR_KONUM[sehir];
  const anahtar = new Request('https://onbellek.local/ara?s=' + encodeURIComponent(sehir + lat + ',' + lon) + '&q=' + encodeURIComponent(sadeMetin(q)));
  const onb = await caches.default.match(anahtar);
  if (onb) { const j = await onb.json(); return yanit({ ...j, onbellek: true }); }
  const depolar = await subeler(sehir, lat, lon);
  if (!depolar.length) return hata(sehir + ' çevresinde Market Fiyatı şubesi bulunamadı', 502);
  const izinli = new Set(depolar);
  const y = await mfIstek('/search', { keywords: q, pages: 0, size: 30, latitude: lat, longitude: lon, distance: 15, depots: depolar });
  const sonuc = [];
  for (const c of (y && y.content) || []) {
    const marketler = {};
    for (const d of c.productDepotInfoList || []) {
      if (!izinli.has(d.depotId) || !(d.price > 0)) continue;
      const kod = marketKodu(d.marketAdi || d.depotName);
      if (!marketler[kod] || d.price < marketler[kod].fiyat) marketler[kod] = { fiyat: Math.round(d.price * 100) / 100, sube: d.depotName || '', birim_fiyat: d.unitPrice || '', zaman: d.indexTime || '' };
    }
    if (!Object.keys(marketler).length) continue; // bu sehirde satilmiyor
    const boy = c.refinedVolumeOrWeight ? String(c.refinedVolumeOrWeight) : '';
    sonuc.push({ mf_id: String(c.id || ''), baslik: metin(c.title, 120), marka: metin(c.brand, 40), miktar: boy, kategori: metin((c.categories || [])[0] || c.main_category || '', 40), marketler });
  }
  const veri = { kaynak: 'marketfiyati', kanal: 'magaza', sehir, q, zaman: new Date().toISOString(), sonuc };
  const kayit = new Response(JSON.stringify(veri), { headers: { 'Content-Type': 'application/json', 'Cache-Control': 'max-age=1200' } });
  if (ctx && ctx.waitUntil) ctx.waitUntil(caches.default.put(anahtar, kayit)); else await caches.default.put(anahtar, kayit);
  return yanit(veri);
}

// ---------------------------------------------------------------------------
// Hesaplar (yonetici onayli giris). Cloudflare KV gerekir: Workers KV'de bir alan
// acip bu Worker'a HESAPLAR adiyla baglayin. Bagli degilse /hesap uclari 503 doner,
// diger her sey eskisi gibi calisir.
//   POST /hesap/kayit  {"ad","sifre"}  -> {"durum":"bekliyor"} ya da ilk yonetici icin {"durum":"aktif","rol":"yonetici"}
//        Henuz yonetici yoksa ve istek dogru X-Erisim-Kodu tasiyorsa hesap yonetici ve aktif olur.
//   POST /hesap/giris  {"ad","sifre"}  -> {"jeton","ad","id","rol"}  (bekliyor/kapali: 403 + "durum")
//   POST /hesap/ben    Authorization: Bearer <jeton> -> {"ad","id","rol","durum"}
//   POST /hesap/liste  (yonetici) -> {"hesaplar":[{"ad","id","rol","durum","olus","onay"}]}
//   POST /hesap/karar  (yonetici) {"id","karar":"onayla"|"kapat"|"sil"} -> {"tamam":true}
//   POST /hesap/cikis  -> jetonu siler
//   POST /hesap/sil    {"ad","sifre"} -> hesabi ve tum oturumlarini kalici olarak siler (bekleyen hesaplar da).
//        Uygulamadaki "Hesabimi sil" ve web'deki hesap silme sayfasi bunu kullanir (Google Play sarti).
// Sifreler PBKDF2-SHA256 (100000 tur, rastgele tuz) ile saklanir; sifrenin kendisi hicbir yerde tutulmaz.
// Anahtarlar: h:<ad kucuk harf> -> hesap, j:<jeton> -> {id, ad} (90 gun), d:<ad> -> yanlis deneme sayaci (15 dk).
const JETON_GUN = 90, DENEME_SINIR = 8;
const hAd = (ad) => String(ad || '').replace(/\s+/g, ' ').trim();
const hAnahtar = (ad) => 'h:' + hAd(ad).toLocaleLowerCase('tr');
const hex = (b) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, '0')).join('');
const rastgele = (n) => hex(crypto.getRandomValues(new Uint8Array(n)));

async function sifreOzeti(sifre, tuz) {
  const k = await crypto.subtle.importKey('raw', new TextEncoder().encode(sifre), 'PBKDF2', false, ['deriveBits']);
  const b = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: new TextEncoder().encode(tuz), iterations: 100000 }, k, 256);
  return hex(b);
}
function esitMi(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false;
  let f = 0; for (let i = 0; i < a.length; i++) f |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return f === 0;
}
async function hesaplar(kv) {
  const out = []; let cursor;
  do {
    const r = await kv.list({ prefix: 'h:', cursor });
    for (const k of r.keys) { const h = await kv.get(k.name, 'json'); if (h) out.push(h); }
    cursor = r.list_complete ? null : r.cursor;
  } while (cursor);
  return out;
}
async function jetonHesap(env, request) {
  const m = /^Bearer\s+([a-f0-9]{64})$/i.exec(request.headers.get('Authorization') || '');
  if (!m) return null;
  const j = await env.HESAPLAR.get('j:' + m[1], 'json');
  if (!j) return null;
  const h = await env.HESAPLAR.get(hAnahtar(j.ad), 'json');
  if (!h || h.id !== j.id) return null;
  return { h, jeton: m[1] };
}
const hesapOzet = (h) => ({ ad: h.ad, id: h.id, rol: h.rol, durum: h.durum, olus: h.olus, onay: h.onay || null });

async function hesapIstegi(request, env, yol) {
  const kv = env.HESAPLAR;
  if (!kv) return hata('Sunucuda hesap deposu (HESAPLAR) bağlı değil', 503);
  if (Number(request.headers.get('Content-Length') || 0) > 2000) return hata('İstek çok büyük', 413);
  let g = {};
  try { g = await request.json(); } catch (e) { g = {}; }

  if (yol === '/hesap/kayit' || yol === '/hesap/giris' || yol === '/hesap/sil') {
    const ad = hAd(g.ad), sifre = typeof g.sifre === 'string' ? g.sifre : '';
    if (!/^[\p{L}\p{N} ._-]{2,30}$/u.test(ad)) return hata('Kullanıcı adı 2-30 karakter olmalı (harf, rakam, boşluk, . _ -)', 400);
    if (sifre.length < 6 || sifre.length > 100) return hata('Şifre en az 6 karakter olmalı', 400);
    const anahtar = hAnahtar(ad);

    if (yol === '/hesap/kayit') {
      if (await kv.get(anahtar)) return hata('Bu kullanıcı adı alınmış', 409);
      const hepsi = await hesaplar(kv);
      const yoneticiVar = hepsi.some((h) => h.rol === 'yonetici' && h.durum === 'aktif');
      const ilkYonetici = !yoneticiVar && env.ERISIM_KODU && request.headers.get('X-Erisim-Kodu') === env.ERISIM_KODU;
      const tuz = rastgele(16);
      const h = { id: 'h' + rastgele(8), ad, ozet: await sifreOzeti(sifre, tuz), tuz, rol: ilkYonetici ? 'yonetici' : 'uye',
        durum: ilkYonetici ? 'aktif' : 'bekliyor', olus: new Date().toISOString(), onay: ilkYonetici ? 'ilk yönetici' : null };
      await kv.put(anahtar, JSON.stringify(h));
      return yanit({ durum: h.durum, rol: h.rol });
    }

    // giris ve silme: once sifre dogrulanir
    const dk = 'd:' + anahtar.slice(2);
    const deneme = Number(await kv.get(dk)) || 0;
    if (deneme >= DENEME_SINIR) return hata('Çok fazla yanlış deneme. 15 dakika sonra tekrar dene.', 429);
    const h = await kv.get(anahtar, 'json');
    if (!h || !esitMi(await sifreOzeti(sifre, h.tuz), h.ozet)) {
      await kv.put(dk, String(deneme + 1), { expirationTtl: 900 });
      return hata('Kullanıcı adı ya da şifre yanlış', 401);
    }
    if (yol === '/hesap/sil') {
      await kv.delete(anahtar);
      let cursor;
      do {
        const r = await kv.list({ prefix: 'j:', cursor });
        for (const k of r.keys) { const j = await kv.get(k.name, 'json'); if (j && j.id === h.id) await kv.delete(k.name); }
        cursor = r.list_complete ? null : r.cursor;
      } while (cursor);
      await kv.delete(dk);
      return yanit({ tamam: true, silindi: h.ad });
    }
    if (h.durum !== 'aktif') return yanit({ hata: h.durum === 'bekliyor' ? 'Hesabın yönetici onayı bekliyor' : 'Hesabın kapatılmış', durum: h.durum }, 403);
    const jeton = rastgele(32);
    await kv.put('j:' + jeton, JSON.stringify({ id: h.id, ad: h.ad }), { expirationTtl: JETON_GUN * 86400 });
    return yanit({ jeton, ad: h.ad, id: h.id, rol: h.rol });
  }

  const oturum = await jetonHesap(env, request);
  if (!oturum) return hata('Oturum geçersiz, yeniden giriş yap', 401);
  const ben = oturum.h;
  if (yol === '/hesap/cikis') { await kv.delete('j:' + oturum.jeton); return yanit({ tamam: true }); }
  if (ben.durum !== 'aktif') return yanit({ hata: 'Hesabın aktif değil', durum: ben.durum }, 403);
  if (yol === '/hesap/ben') return yanit(hesapOzet(ben));
  if (ben.rol !== 'yonetici') return hata('Bu işlem yalnız yönetici içindir', 403);

  if (yol === '/hesap/liste') {
    const hepsi = (await hesaplar(kv)).map(hesapOzet).sort((a, b) => (a.durum === 'bekliyor' ? 0 : 1) - (b.durum === 'bekliyor' ? 0 : 1) || String(a.olus).localeCompare(String(b.olus)));
    return yanit({ hesaplar: hepsi });
  }
  if (yol === '/hesap/karar') {
    const hedef = (await hesaplar(kv)).find((h) => h.id === g.id);
    if (!hedef) return hata('Hesap bulunamadı', 404);
    if (hedef.id === ben.id) return hata('Kendi hesabını değiştiremezsin', 400);
    if (g.karar === 'sil') { await kv.delete(hAnahtar(hedef.ad)); return yanit({ tamam: true }); }
    if (g.karar !== 'onayla' && g.karar !== 'kapat') return hata('Geçersiz karar', 400);
    hedef.durum = g.karar === 'onayla' ? 'aktif' : 'kapali';
    hedef.onay = g.karar === 'onayla' ? ben.ad + ' · ' + new Date().toISOString() : null;
    await kv.put(hAnahtar(hedef.ad), JSON.stringify(hedef));
    return yanit({ tamam: true, durum: hedef.durum });
  }
  return hata('Bilinmeyen hesap işlemi', 404);
}

// ---------------------------------------------------------------------------
// Fis deposu. Kisisel harcama bilgisi oldugu icin GitHub deposuna YAZILMAZ; yalniz bu Worker'a
// FISLER adiyla baglanan Cloudflare KV alaninda durur. Fotograf saklanmaz.
//   POST /fis  {"anahtar":"<32 hex>","islem":...}   (X-Erisim-Kodu zorunlu)
//     yaz   {"fisler":[...en cok 20]}  -> {"yazilan":[id]}   silinmis fis yeniden yazilmaz
//     liste                            -> {"fisler":[{"id","tarih"} | {"id","sil":true}]}
//     al    {"idler":[...en cok 50]}   -> {"fisler":[...]}
//     sil   {"idler":[...en cok 50]}   -> {"silinen":[id]}   (180 gun "silindi" izi kalir, diger telefon da silsin diye)
//     bosalt                           -> {"silinen":n,"bitti":true|false}   (istege bagli "idler")   hepsini kalici siler
// anahtar her kullanicinin telefonunda rastgele uretilir; sunucuda yalniz SHA-256 ozeti anahtar adinda
// kullanilir. Erisim kodunu bilen baska bir kullanici, bu anahtari bilmeden fisleri goremez.
const FIS_ID = /^f[a-z0-9]{6,30}$/, FIS_EN_BUYUK = 1000000;
function fisTemizle(f) {
  if (!f || typeof f !== 'object' || !FIS_ID.test(f.id) || !tarihOku(f.tarih) || !Array.isArray(f.satirlar)) return null;
  const n = (x, y = 0) => (typeof x === 'number' && isFinite(x) && Math.abs(x) < 1e7 ? x : y), m = (x, u) => metin(x, u) || '';
  const satirlar = f.satirlar.slice(0, 200).map((s) => {
    s = s && typeof s === 'object' ? s : {};
    const u = s.u && typeof s.u === 'object' ? s.u : null, ref = s.ref && typeof s.ref === 'object' && JSON.stringify(s.ref).length <= 600 ? s.ref : null;
    return { tur: m(s.tur, 10), ham: m(s.ham, 120), ad: m(s.ad, 120), barkod: m(s.barkod, 14) || null, adet: n(s.adet, 1) || 1, tartili: !!s.tartili, paket: m(s.paket, 40),
      tutar: n(s.tutar), indirim: n(s.indirim), odenen: n(s.odenen), it: m(s.it, 40) || null, ev: !!s.ev, ref,
      u: u ? { kid: m(u.kid, 60) || null, barkod: m(u.barkod, 14), ad: m(u.ad, 160) } : null };
  });
  return { id: f.id, t: m(f.t, 40), tarih: f.tarih, saat: m(f.saat, 5), m: m(f.m, 40), market: m(f.market, 60), toplam: n(f.toplam), genel: n(f.genel), satirlar };
}
async function fisDeposu(request, kv) {
  const ham = await request.text();
  if (ham.length > FIS_EN_BUYUK) return hata('İstek çok büyük', 413);
  let g; try { g = JSON.parse(ham); } catch (e) { return hata('Geçersiz istek', 400); }
  if (!g || typeof g.anahtar !== 'string' || !/^[a-f0-9]{32}$/.test(g.anahtar)) return hata('Fiş anahtarı geçersiz', 400);
  const on = 'f:' + hex(await crypto.subtle.digest('SHA-256', new TextEncoder().encode('fis:' + g.anahtar))) + ':';
  const idler = (Array.isArray(g.idler) ? g.idler : []).filter((x) => typeof x === 'string' && FIS_ID.test(x)).slice(0, 50);
  const liste = async () => {
    const out = []; let cursor;
    do { const r = await kv.list({ prefix: on, cursor }); out.push(...r.keys); cursor = r.list_complete ? null : r.cursor; } while (cursor);
    return out;
  };
  if (g.islem === 'liste') return yanit({ fisler: (await liste()).map((k) => Object.assign({ id: k.name.slice(on.length) }, k.metadata || {})) });
  if (g.islem === 'al') return yanit({ fisler: (await Promise.all(idler.map((id) => kv.get(on + id, 'json')))).filter((f) => f && !f.sil) });
  if (g.islem === 'yaz') {
    const yazilan = [];
    for (const x of (Array.isArray(g.fisler) ? g.fisler : []).slice(0, 20)) {
      const f = fisTemizle(x); if (!f) continue;
      const eski = await kv.get(on + f.id, 'json');
      if (!eski) await kv.put(on + f.id, JSON.stringify(f), { metadata: { tarih: f.tarih } });
      yazilan.push(f.id);
    }
    return yanit({ yazilan });
  }
  if (g.islem === 'sil') {
    for (const id of idler) await kv.put(on + id, '{"sil":true}', { metadata: { sil: true }, expirationTtl: 180 * 86400 });
    return yanit({ silinen: idler });
  }
  if (g.islem === 'bosalt') {
    // KV listesi yeni yazilan kaydi bir dakikaya kadar gostermeyebilir: telefonun bildigi idler de silinir.
    const l = (await liste()).map((k) => k.name), ek = (Array.isArray(g.idler) ? g.idler : []).filter((x) => typeof x === 'string' && FIS_ID.test(x)).slice(0, 300).map((x) => on + x);
    const hepsi = [...new Set(l.slice(0, 500).concat(ek))]; for (const k of hepsi) await kv.delete(k);
    return yanit({ silinen: hepsi.length, bitti: l.length <= 500 });
  }
  return hata('Bilinmeyen fiş işlemi', 400);
}

export default {
  // Beklenmeyen her hata CORS basligiyla JSON doner; yoksa uygulama yalniz "Failed to fetch" gorur.
  async fetch(request, env, ctx) {
    try { return await isle(request, env, ctx); }
    catch (e) { return hata('Sunucu hatası: ' + String((e && e.message) || e).slice(0, 200), 500); }
  },
};

async function isle(request, env, ctx) {
  {
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: CORS });

    if (request.method === 'GET') {
      return yanit({ durum: 'hazir', anahtar: !!env.GEMINI_API_KEY, erisimKoduVar: !!env.ERISIM_KODU, urunTakibi: !!(env.GITHUB_TOKEN && env.ERISIM_KODU), guncelleme: !!(env.GITHUB_TOKEN && env.ERISIM_KODU), ara: true, site: true, asistan: true, fiyatOku: true, fisOku: true, kesif: true, hesap: !!env.HESAPLAR, fisDepo: !!(env.FISLER && env.ERISIM_KODU) });
    }
    if (request.method !== 'POST') return hata('Yalnızca POST kabul edilir', 405);

    if (new URL(request.url).pathname.startsWith('/hesap/')) {
      try { return await hesapIstegi(request, env, new URL(request.url).pathname.replace(/\/+$/, '')); } catch (e) { return hata('Hesap sunucusu hatası', 500); }
    }

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/ara') {
      if (env.ERISIM_KODU && request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      if (Number(request.headers.get('Content-Length') || 0) > 2000) return hata('İstek çok büyük', 413);
      let girdi = {};
      try { girdi = await request.json(); } catch (e) { return hata('Geçersiz istek', 400); }
      try { return await canliAra(girdi, ctx); } catch (e) { return hata('Market Fiyatı’na ulaşılamadı: ' + (e && e.message || 'bağlantı hatası'), 502); }
    }

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/fis') {
      if (!env.FISLER) return hata('Sunucuda fiş deposu (FISLER) bağlı değil', 503);
      if (!env.ERISIM_KODU || request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      try { return await fisDeposu(request, env.FISLER); } catch (e) { return hata('Fiş deposu hatası (günlük ücretsiz sınır dolmuş olabilir)', 502); }
    }

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/guncelle') {
      if (!env.GITHUB_TOKEN || !env.ERISIM_KODU) return hata('Sunucuda GITHUB_TOKEN ve ERISIM_KODU ayarlanmalı', 500);
      if (request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      if (Number(request.headers.get('Content-Length') || 0) > 4000) return hata('İstek çok büyük', 413);
      let girdi = {};
      try { girdi = await request.json(); } catch (e) { girdi = {}; }
      try { return await guncelleIste(env, girdi); } catch (e) { return hata('GitHub bağlantı hatası', 502); }
    }

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/asistan') {
      if (!env.GEMINI_API_KEY) return hata('Sunucuda GEMINI_API_KEY ayarlanmamış', 500);
      if (!env.ERISIM_KODU || request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      if (Number(request.headers.get('Content-Length') || 0) > ASISTAN_EN_BUYUK) return hata('Konuşma çok uzun', 413);
      let girdi;
      try { girdi = await request.json(); } catch (e) { return hata('Geçersiz istek', 400); }
      try { return await asistan(env, girdi); } catch (e) { return hata('Asistan bağlantı hatası', 502); }
    }

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/kesif') {
      if (!env.GEMINI_API_KEY) return hata('Sunucuda GEMINI_API_KEY ayarlanmamış', 500);
      if (!env.ERISIM_KODU || request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      if (Number(request.headers.get('Content-Length') || 0) > 1000) return hata('İstek çok büyük', 413);
      let girdi;
      try { girdi = await request.json(); } catch (e) { return hata('Geçersiz istek', 400); }
      try { return await marketKesfet(env, girdi); } catch (e) { return hata('Keşif bağlantı hatası', 502); }
    }

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/site') {
      if (!env.GITHUB_TOKEN || !env.ERISIM_KODU) return hata('Sunucuda GITHUB_TOKEN ve ERISIM_KODU ayarlanmalı', 500);
      if (request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      if (Number(request.headers.get('Content-Length') || 0) > 2000) return hata('İstek çok büyük', 413);
      let girdi;
      try { girdi = await request.json(); } catch (e) { return hata('Geçersiz istek', 400); }
      try { return await siteKaydet(env, girdi); } catch (e) { return hata('GitHub bağlantı hatası', 502); }
    }

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/urun') {
      if (!env.GITHUB_TOKEN) return hata('Sunucuda GITHUB_TOKEN ayarlanmamış', 500);
      if (!env.ERISIM_KODU) return hata('Ürün takibi için sunucuda ERISIM_KODU ayarlanmalı', 500);
      if (request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      if (Number(request.headers.get('Content-Length') || 0) > 4000) return hata('İstek çok büyük', 413);
      let girdi;
      try { girdi = await request.json(); } catch (e) { return hata('Geçersiz istek', 400); }
      try { return await urunKaydet(env, girdi); } catch (e) { return hata('GitHub bağlantı hatası', 502); }
    }

    if (!env.GEMINI_API_KEY) return hata('Sunucuda GEMINI_API_KEY ayarlanmamış', 500);
    if (env.ERISIM_KODU && request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);

    const boy = Number(request.headers.get('Content-Length') || 0);
    if (boy > EN_BUYUK_FIS + 4000) return hata('Fotoğraf çok büyük', 413);

    let istek;
    try { istek = await request.json(); } catch (e) { return hata('Geçersiz istek', 400); }

    const FOTO = /^data:(image\/(?:jpeg|png|webp|heic|heif));base64,([A-Za-z0-9+/=]+)$/;
    if (istek?.mod === 'fis') {
      const liste = (Array.isArray(istek.fotolar) && istek.fotolar.length ? istek.fotolar : [istek.foto]).slice(0, 8).map((f) => FOTO.exec(String(f || '')));
      if (liste.some((f) => !f)) return hata('Fotoğraf bulunamadı (data:image/...;base64 bekleniyor)', 400);
      if (liste.reduce((a, f) => a + f[2].length, 0) > EN_BUYUK_FIS) return hata('Fotoğraflar çok büyük', 413);
      try {
        const s = await geminiSor(env, liste[0][1], liste[0][2], null, TALIMAT_FIS, liste.slice(1));
        if (s.anahtarHatasi) return hata('Gemini anahtarı geçersiz ya da yetkisiz', 502);
        if (s.hata) return hata(s.hata, 502);
        return yanit({ ...fisDuzenle(s.sonuc), model: s.model });
      } catch (e) { return hata('Fiş okunurken bağlantı hatası', 502); }
    }
    const m = FOTO.exec(String(istek?.foto || ''));
    if (!m) return hata('Fotoğraf bulunamadı (data:image/...;base64 bekleniyor)', 400);
    if (m[2].length > EN_BUYUK_FOTO) return hata('Fotoğraf çok büyük', 413);

    let barkod = String(istek?.barkod || '').replace(/\D/g, '');
    if (!/^\d{8,14}$/.test(barkod)) barkod = null;

    const fiyatModu = istek?.mod === 'fiyat';
    try {
      const s = await geminiSor(env, m[1], m[2], fiyatModu ? null : barkod, fiyatModu ? TALIMAT_FIYAT : null);
      if (s.anahtarHatasi) return hata('Gemini anahtarı geçersiz ya da yetkisiz', 502);
      if (s.hata) return hata(s.hata, 502);
      if (fiyatModu) return yanit({ ...fiyatDuzenle(s.sonuc), model: s.model });
      return yanit({ ...duzenle(s.sonuc, barkod), model: s.model });
    } catch (e) {
      return hata('Tanıma sırasında bağlantı hatası', 502);
    }
  }
}
