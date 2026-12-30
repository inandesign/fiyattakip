"""Marketlerin Instagram paylasimlarindaki firsatlar (resmi Meta API: Business Discovery).

Instagram ve X kurallari girissiz otomatik okumayi yasaklar; bu yuzden yalniz resmi API kullanilir.
Gerekenler (GitHub Secrets, kullanici kendisi girer):
  IG_ERISIM_ANAHTARI  Meta kullanici erisim anahtari (instagram_basic, pages_read_engagement izinli)
  IG_HESAP_ID         Kullanicinin Instagram profesyonel hesap kimligi (1784... ile baslar)
Yoksa bu kaynak atlanir. Takip edilen hesaplar sosyal.json'da; yeni paylasimlar bir kez Gemini ile
okunur (resim + aciklama), sonuc veri/sosyal.json'da saklanir, 14 gunden eski paylasimlar silinir.
"""
import json, os, re, time, urllib.parse, urllib.request, urllib.error
from datetime import datetime, timedelta

import katalog

GRAPH = "https://graph.facebook.com/" + os.environ.get("IG_API_SURUM", "v26.0")
SAKLAMA_GUN = 14
EN_COK_YENI = int(os.environ.get("SOSYAL_EN_COK", "12"))  # bir turda Gemini'ye gidecek en fazla yeni paylasim (gunde 8 tur)
SURE_DAKIKA = float(os.environ.get("SOSYAL_DAKIKA", "15"))  # Instagram okumasina bir turda ayrilan en fazla sure
GEMINI_SN = int(os.environ.get("SOSYAL_GEMINI_SN", "120"))  # paylasim basina Gemini zaman asimi (model basina)
# Paylasimlar once genis kotali modelle okunur; gunde 8 tur, flash modellerinin kucuk gunluk kotasini bitirmesin
ILK_MODEL = os.environ.get("SOSYAL_MODEL", "gemini-3.5-flash-lite")
RESIM_EN_COK = int(os.environ.get("SOSYAL_RESIM", "3"))
RESIM_YEREL = 12  # yerel marketler butun brosurunu coklu paylasimin resimlerine koyuyor: hepsi okunur
RESIM_DILIM = 3   # Gemini'ye bir istekte giden resim sayisi
FIRSAT_KELIME = re.compile(r"tl|₺|fiyat|indirim|kampanya|fırsat|firsat|aktüel|aktuel|%|kart|money|hafta sonu|bedava|öde|ode", re.I)

TALIMAT = """Bu, bir Türk marketinin Instagram paylaşımı (resim(ler) ve açıklama metni aşağıda).
Paylaşımda fiyatı AÇIKÇA yazan her ürünü çıkar. Yalnız JSON nesne döndür:
{"gecerlilik_bas": "YYYY-AA-GG ya da null", "gecerlilik_bit": "YYYY-AA-GG ya da null",
 "urunler": [{"marka": "...", "urun": "marka hariç ürün adı ve çeşidi", "miktar": "500 ml / 1 kg / 12 adet gibi, yoksa boş",
   "fiyat": sayı (TL), "eski_fiyat": sayı ya da null, "kosul": "kart ile, uygulamaya özel, 2 al 1 öde gibi, yoksa boş",
   "cesit": "aroma/renk/tür, yoksa boş", "adet": paketteki adet ya da null,
   "kategori": "Gıda | İçecek | Temizlik | Kişisel bakım | Kozmetik | Bebek | Ev ve mutfak | Giyim | Elektronik | Diğer",
   "aciklama": "paylaşımda yazan kısa ek bilgi, en çok 60 harf, yoksa boş"}]}
Kurallar: Fiyatı okunamayan ya da emin olmadığın ürünü YAZMA. Fiyat yoksa (yalnız duyuru, çekiliş, tarif) urunler boş dizi olsun.
Yıl yazmıyorsa paylaşım tarihindeki yılı kullan. Tahmin yürütme."""


def _graph(yol, params, anahtar):
    params = dict(params, access_token=anahtar)
    url = f"{GRAPH}/{yol}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=40) as y:
            return json.loads(y.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8", "replace")).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise RuntimeError(f"HTTP {e.code} {msg[:160]}")


def paylasimlar(kullanici, hesap_id, anahtar, adet=12):
    alanlar = (f"business_discovery.username({kullanici})"
               f"{{username,name,media.limit({adet}){{id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,"
               f"children{{media_type,media_url,thumbnail_url}}}}}}")
    v = _graph(hesap_id, {"fields": alanlar}, anahtar)
    return ((v.get("business_discovery") or {}).get("media") or {}).get("data") or []


def _resimler(p, en_cok=4):
    adresler = []
    if p.get("media_type") == "CAROUSEL_ALBUM":
        for c in ((p.get("children") or {}).get("data") or []):
            adresler.append(c.get("media_url") if c.get("media_type") == "IMAGE" else c.get("thumbnail_url"))
    else:
        adresler.append(p.get("media_url") if p.get("media_type") == "IMAGE" else p.get("thumbnail_url"))
    sonuc = []
    for a in [a for a in adresler if a][:en_cok]:
        try:
            with urllib.request.urlopen(urllib.request.Request(a), timeout=40) as y:
                b = y.read(8 * 1024 * 1024)
            sonuc.append(("image/png" if b[:4] == b"\x89PNG" else "image/jpeg", b))
        except Exception:
            continue
    return sonuc


def _resim_sayisi(p):
    return len((p.get("children") or {}).get("data") or []) or 1


def _eksik_okunmus(kayit, h, p, bugun):
    """Yerel marketin hala gecerli paylasiminin yalniz ilk resimleri mi okunmus?"""
    return bool(h.get("sehir") and kayit.get("model") and (kayit.get("bit") or "") >= bugun
                and min(_resim_sayisi(p), RESIM_YEREL) > kayit.get("resim", RESIM_EN_COK))


def _paylasim_oku(resimler, talimat, anahtar):
    """Resimleri RESIM_DILIM'lik parcalarla okur: (urunler, model, gecerlilik bilgisi, okunan resim sayisi)"""
    urunler, model, meta, okunan = [], None, {}, 0
    for i in range(0, len(resimler), RESIM_DILIM):
        parca = resimler[i:i + RESIM_DILIM]
        try:
            yeni, model = katalog.gemini_oku(parca[0][1], anahtar, mime=parca[0][0], talimat=talimat, ekler=parca[1:],
                                             zaman_asimi=GEMINI_SN, deneme_sayisi=1, ilk_model=model or ILK_MODEL)
        except Exception as e:
            if not okunan:
                raise
            print(f"  {i + 1}. resimden sonrasi okunamadi, sonraki turda denenecek: {e}"[:200], flush=True)
            break
        for k in ("gecerlilik_bas", "gecerlilik_bit"):
            meta[k] = meta.get(k) or _tarih((katalog.SON_NESNE or {}).get(k))
        gorulen = {(u["marka"], u["urun"], u["miktar"], u["fiyat"]) for u in urunler}
        urunler += [u for u in yeni if (u["marka"], u["urun"], u["miktar"], u["fiyat"]) not in gorulen]
        okunan += len(parca)
        time.sleep(2)
    return urunler, model, meta, okunan


def _biteni_bosalt(onbellek, bugun):
    """Suresi biten paylasimin urunleri atilir ama kaydi 14 gun kalir: silinirse her turda yeniden Gemini'ye gider."""
    for v in onbellek.values():
        if v.get("bit") and v["bit"] < bugun:
            v["urunler"] = []


def _tarih(s):
    return s if isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else None


def sirala(adaylar):
    """Her hesabin once en yeni paylasimi, sonra ikincisi... (hesaplar sirayla; gunde cok paylasan tek hesap sureyi
    doldurmaz). Yerel marketlerin (sosyal.json'da "sehir" yazan) cogunun baska fiyat kaynagi yok: her zincir
    paylasimina karsi iki yerel paylasim okunur."""
    gruplar = {True: [], False: []}
    sayac = {}
    for a in sorted(adaylar, key=lambda a: a[0], reverse=True):
        ad = a[1].get("instagram")
        sayac[ad] = sayac.get(ad, 0) + 1
        gruplar[bool(a[1].get("sehir"))].append((sayac[ad], a))
    yerel, zincir = ([a for _, a in sorted(gruplar[k], key=lambda x: x[0])] for k in (True, False))
    sonuc = []
    while yerel or zincir:
        sonuc += yerel[:2] + zincir[:1]
        yerel, zincir = yerel[2:], zincir[1:]
    return sonuc


def sosyal_guncelle(onbellek, hesaplar, bugun, durum):
    """onbellek: veri/sosyal.json (paylasim id -> kayit). hesaplar: [{kod, magaza, instagram}]"""
    anahtar = os.environ.get("IG_ERISIM_ANAHTARI", "").strip()
    hesap_id = os.environ.get("IG_HESAP_ID", "").strip()
    gemini = os.environ.get("GEMINI_API_KEY", "").strip()
    sinir = (datetime.strptime(bugun, "%Y-%m-%d") - timedelta(days=SAKLAMA_GUN)).strftime("%Y-%m-%d")
    for k in [k for k, v in onbellek.items() if (v.get("tarih") or "") < sinir]:
        del onbellek[k]
    _biteni_bosalt(onbellek, bugun)
    if not (anahtar and hesap_id):
        durum["hatalar"].append("IG_ERISIM_ANAHTARI / IG_HESAP_ID yok: Instagram okunmadi")
        return
    if not gemini:
        durum["hatalar"].append("GEMINI_API_KEY yok: paylasim resimleri okunamaz")
        return
    # Once tum hesaplarin paylasimlari toplanir, sonra sirala() ile okunur: boylece ilk hesap
    # tum sureyi yemez. Tur suresi sinirli (SOSYAL_DAKIKA); kalanlar bir sonraki tura kalir.
    bitis = time.monotonic() + SURE_DAKIKA * 60
    adaylar = []
    for h in hesaplar:
        if not h.get("instagram"):
            continue
        try:
            liste = paylasimlar(h["instagram"], hesap_id, anahtar)
            durum.setdefault("hesaplar", {})[h["instagram"]] = len(liste)
        except Exception as e:
            durum["hata"] += 1
            durum["hatalar"].append(f"@{h['instagram']}: {e}"[:200])
            print(f"Instagram @{h['instagram']}: {e}", flush=True)
            continue
        for p in liste:
            tarih = (p.get("timestamp") or "")[:10]
            if tarih < sinir or (p["id"] in onbellek and not _eksik_okunmus(onbellek[p["id"]], h, p, bugun)):
                continue
            aciklama = (p.get("caption") or "")[:2000]
            kayit = {"id": p["id"], "kod": h["kod"], "magaza": h["magaza"], "hesap": h["instagram"], "tarih": tarih,
                     "sayfa": p.get("permalink"), "pdf": None, "baslik": aciklama.split("\n")[0][:100], "urunler": []}
            # Fiyat izi olmayan videolar (cekilis, tarif, duyuru) Gemini'ye gonderilmez
            if not FIRSAT_KELIME.search(aciklama) and p.get("media_type") == "VIDEO":
                onbellek[p["id"]] = kayit
                continue
            adaylar.append((p.get("timestamp") or "", h, p, kayit, aciklama))
    adaylar = sirala(adaylar)
    yeni = 0
    for _, h, p, kayit, aciklama in adaylar:
        if yeni >= EN_COK_YENI or time.monotonic() > bitis:
            durum["bekleyen"] = durum.get("bekleyen", 0) + 1
            continue
        tarih = kayit["tarih"]
        resimler = _resimler(p, en_cok=RESIM_YEREL if h.get("sehir") else RESIM_EN_COK)
        if not resimler:
            onbellek.setdefault(p["id"], kayit)
            continue
        yeni += 1
        try:
            ek = f"\n\nPaylaşım tarihi: {tarih}\nAçıklama metni:\n{aciklama}"
            sonuc, model, meta, okunan = _paylasim_oku(resimler, TALIMAT + ek, gemini)
            kayit["urunler"] = sonuc
            kayit["model"] = model
            kayit["resim"] = okunan
            kayit["bas"] = _tarih(meta.get("gecerlilik_bas")) or tarih
            kayit["bit"] = _tarih(meta.get("gecerlilik_bit")) or (
                datetime.strptime(tarih, "%Y-%m-%d") + timedelta(days=7)).strftime("%Y-%m-%d")
            kayit["bitis_tahmini"] = not _tarih(meta.get("gecerlilik_bit"))
            onbellek[p["id"]] = kayit
            durum["basarili"] += 1
            print(f"  @{h['instagram']} {tarih}: {len(sonuc)} urun ({okunan}/{_resim_sayisi(p)} resim)", flush=True)
        except Exception as e:
            # Okunamayan paylasim onbellege yazilmaz: sonraki turda yeniden denenir
            durum["hata"] += 1
            durum["hatalar"].append(f"@{h['instagram']} {p['id']}: {e}"[:200])
            print(f"  @{h['instagram']} {tarih}: HATA {e}"[:200], flush=True)
        time.sleep(2)
    _biteni_bosalt(onbellek, bugun)
    if durum.get("bekleyen"):
        print(f"Instagram: {durum['bekleyen']} paylasim sure/sinir nedeniyle sonraki tura kaldi", flush=True)
