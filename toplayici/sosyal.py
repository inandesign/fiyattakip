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
EN_COK_YENI = int(os.environ.get("SOSYAL_EN_COK", "40"))  # bir turda Gemini'ye gidecek en fazla yeni paylasim
FIRSAT_KELIME = re.compile(r"tl|₺|fiyat|indirim|kampanya|fırsat|firsat|aktüel|aktuel|%|kart|money|hafta sonu|bedava|öde|ode", re.I)

TALIMAT = """Bu, bir Türk marketinin Instagram paylaşımı (resim(ler) ve açıklama metni aşağıda).
Paylaşımda fiyatı AÇIKÇA yazan her ürünü çıkar. Yalnız JSON nesne döndür:
{"gecerlilik_bas": "YYYY-AA-GG ya da null", "gecerlilik_bit": "YYYY-AA-GG ya da null",
 "urunler": [{"marka": "...", "urun": "marka hariç ürün adı ve çeşidi", "miktar": "500 ml / 1 kg / 12 adet gibi, yoksa boş",
   "fiyat": sayı (TL), "eski_fiyat": sayı ya da null, "kosul": "kart ile, uygulamaya özel, 2 al 1 öde gibi, yoksa boş"}]}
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


def _tarih(s):
    return s if isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else None


def sosyal_guncelle(onbellek, hesaplar, bugun, durum):
    """onbellek: veri/sosyal.json (paylasim id -> kayit). hesaplar: [{kod, magaza, instagram}]"""
    anahtar = os.environ.get("IG_ERISIM_ANAHTARI", "").strip()
    hesap_id = os.environ.get("IG_HESAP_ID", "").strip()
    gemini = os.environ.get("GEMINI_API_KEY", "").strip()
    sinir = (datetime.strptime(bugun, "%Y-%m-%d") - timedelta(days=SAKLAMA_GUN)).strftime("%Y-%m-%d")
    for k in [k for k, v in onbellek.items() if (v.get("tarih") or "") < sinir or (v.get("bit") and v["bit"] < bugun)]:
        del onbellek[k]
    if not (anahtar and hesap_id):
        durum["hatalar"].append("IG_ERISIM_ANAHTARI / IG_HESAP_ID yok: Instagram okunmadi")
        return
    if not gemini:
        durum["hatalar"].append("GEMINI_API_KEY yok: paylasim resimleri okunamaz")
        return
    yeni = 0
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
            if p["id"] in onbellek or tarih < sinir:
                continue
            aciklama = (p.get("caption") or "")[:2000]
            kayit = {"id": p["id"], "kod": h["kod"], "magaza": h["magaza"], "hesap": h["instagram"], "tarih": tarih,
                     "sayfa": p.get("permalink"), "pdf": None, "baslik": aciklama.split("\n")[0][:100], "urunler": []}
            # Fiyat izi olmayan paylasimlar (cekilis, tarif, duyuru) Gemini'ye gonderilmez
            if not FIRSAT_KELIME.search(aciklama) and p.get("media_type") == "VIDEO":
                onbellek[p["id"]] = kayit
                continue
            if yeni >= EN_COK_YENI:
                continue
            resimler = _resimler(p)
            if not resimler:
                onbellek[p["id"]] = kayit
                continue
            yeni += 1
            try:
                ek = f"\n\nPaylaşım tarihi: {tarih}\nAçıklama metni:\n{aciklama}"
                sonuc, model = katalog.gemini_oku(resimler[0][1], gemini, mime=resimler[0][0],
                                                  talimat=TALIMAT + ek, ekler=resimler[1:])
                # gemini_oku dizi bekler; nesne donerse ilk dizi alanini (urunler) alir
                kayit["urunler"] = sonuc
                kayit["model"] = model
                meta = katalog.SON_NESNE or {}
                kayit["bas"] = _tarih(meta.get("gecerlilik_bas")) or tarih
                kayit["bit"] = _tarih(meta.get("gecerlilik_bit")) or (
                    datetime.strptime(tarih, "%Y-%m-%d") + timedelta(days=7)).strftime("%Y-%m-%d")
                kayit["bitis_tahmini"] = not _tarih(meta.get("gecerlilik_bit"))
                onbellek[p["id"]] = kayit
                durum["basarili"] += 1
                print(f"  @{h['instagram']} {tarih}: {len(sonuc)} urun", flush=True)
            except Exception as e:
                durum["hata"] += 1
                durum["hatalar"].append(f"@{h['instagram']} {p['id']}: {e}"[:200])
            time.sleep(3)
