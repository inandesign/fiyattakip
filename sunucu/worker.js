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
//   /urun icin ERISIM_KODU zorunludur (depoya yazma izni herkese acik olmasin).
//
// Istek:  POST /  {"foto":"data:image/jpeg;base64,...","barkod":"869..."|null}
// Yanit:  {"marka","urun","cesit","miktar","birim","kategori","barkod","guven","belirsiz":[]}
// Kontrol: GET /  -> {"durum":"hazir","anahtar":true}  (anahtarin kendisini asla gostermez)
// Urun takibi: POST /urun {"id","marka","ad","cesit","miktar","birim","kategori","barkod"}
//              -> {"tamam":true,"id":...}   Silmek icin {"id":..., "sil":true}
// Simdi guncelle: POST /guncelle {"urunler":["id",...]} (bos/yok = tum urunler)
//              -> {"tamam":true,"kapsam":"sepet"|"tum","tahmini_dk":..}  30 dk'da en fazla 1 istek (429 + "sonraki")
//              Depoya istek/guncelle.json yazar; GitHub'daki "Fiyat topla" is akisi bu dosya degisince calisir.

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

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type, X-Erisim-Kodu',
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

async function geminiSor(env, mime, veri, barkod) {
  const ilk = metin(env.GEMINI_MODEL, 60);
  const modeller = [...new Set([ilk, ...YEDEK_MODELLER].filter(Boolean))];
  const ek = barkod ? `\nUygulama bu barkodu okudu: ${barkod}. Ambalajla çelişmiyorsa bunu kullan.` : '';
  const govde = JSON.stringify({
    contents: [{ role: 'user', parts: [{ inline_data: { mime_type: mime, data: veri } }, { text: TALIMAT + ek }] }],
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

export default {
  async fetch(request, env) {
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: CORS });

    if (request.method === 'GET') {
      return yanit({ durum: 'hazir', anahtar: !!env.GEMINI_API_KEY, erisimKoduVar: !!env.ERISIM_KODU, urunTakibi: !!(env.GITHUB_TOKEN && env.ERISIM_KODU), guncelleme: !!(env.GITHUB_TOKEN && env.ERISIM_KODU) });
    }
    if (request.method !== 'POST') return hata('Yalnızca POST kabul edilir', 405);

    if (new URL(request.url).pathname.replace(/\/+$/, '') === '/guncelle') {
      if (!env.GITHUB_TOKEN || !env.ERISIM_KODU) return hata('Sunucuda GITHUB_TOKEN ve ERISIM_KODU ayarlanmalı', 500);
      if (request.headers.get('X-Erisim-Kodu') !== env.ERISIM_KODU) return hata('Erişim kodu yanlış', 401);
      if (Number(request.headers.get('Content-Length') || 0) > 4000) return hata('İstek çok büyük', 413);
      let girdi = {};
      try { girdi = await request.json(); } catch (e) { girdi = {}; }
      try { return await guncelleIste(env, girdi); } catch (e) { return hata('GitHub bağlantı hatası', 502); }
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
    if (boy > EN_BUYUK_FOTO + 2000) return hata('Fotoğraf çok büyük', 413);

    let istek;
    try { istek = await request.json(); } catch (e) { return hata('Geçersiz istek', 400); }

    const m = /^data:(image\/(?:jpeg|png|webp|heic|heif));base64,([A-Za-z0-9+/=]+)$/.exec(String(istek?.foto || ''));
    if (!m) return hata('Fotoğraf bulunamadı (data:image/...;base64 bekleniyor)', 400);
    if (m[2].length > EN_BUYUK_FOTO) return hata('Fotoğraf çok büyük', 413);

    let barkod = String(istek?.barkod || '').replace(/\D/g, '');
    if (!/^\d{8,14}$/.test(barkod)) barkod = null;

    try {
      const s = await geminiSor(env, m[1], m[2], barkod);
      if (s.anahtarHatasi) return hata('Gemini anahtarı geçersiz ya da yetkisiz', 502);
      if (s.hata) return hata(s.hata, 502);
      return yanit({ ...duzenle(s.sonuc, barkod), model: s.model });
    } catch (e) {
      return hata('Tanıma sırasında bağlantı hatası', 502);
    }
  },
};
