#!/usr/bin/env python3
"""Akilli Sepet fiyat toplayici.

GitHub Actions'ta 3 saatte bir calisir; kaynaklar 4 gruba bolunur, her turda bir grup okunur (gruplar.py),
boylece her kaynak gunde iki kez taranir. urunler.json'daki urunleri
sehirler.json'daki sehirler icin arar, sonucu veri/fiyatlar.json'a,
gecmisi veri/gecmis.json'a yazar.

Kaynaklar:
  1) Market Fiyati (TUBITAK, marketfiyati.org.tr): A101, BIM, SOK, Migros,
     CarrefourSA, Tarim Kredi, Hakmar. Sehre gore (konum + mesafe) arar.
  2) akakce.com urun sayfasi (istege bagli, urunde "akakce" adresi varsa):
     kozmetik ve online siteler. Hiz siniri oldugu icin urunler arasi bekler.

Yalniz Python standart kutuphanesi kullanir; kurulum gerekmez.
"""
import gzip
import html as htmlmod
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import katalog  # noqa: E402
import market_kataloglari  # noqa: E402
import sosyal  # noqa: E402
import aktif  # noqa: E402
import brosur_siteleri as bs  # noqa: E402
import gruplar  # noqa: E402

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TR = timezone(timedelta(hours=3))
UA = "AkilliSepetFiyat/1.0 (kisisel kullanim)"
# Ayni ad, arama botlarinin kullandigi standart "Mozilla/5.0 (compatible; Ad)" yaziminda. Ozdilek sayfanin icerigini
# yalniz bu yazimi tanirsa hazirliyor (29 Ara deneyi: eski yazim 0/7, bu yazim 16/17 dolu sayfa). Kimlik gizlenmez.
UA_UYUMLU = "Mozilla/5.0 (compatible; AkilliSepetFiyat/1.0; kisisel kullanim; gunde 2 istek dalgasi)"
MF_API = "https://api.marketfiyati.org.tr/api/v2"
MF_BEKLE = float(os.environ.get("MF_BEKLE", "2"))        # saniye, istekler arasi
AK_BEKLE = float(os.environ.get("AKAKCE_BEKLE", "45"))   # saniye, akakce istekleri arasi
GECMIS_GUN = 75      # her urun-market icin son 75 gun tutulur (uygulama 60 gunluk ortalamaya bakar)
GECMIS_SIK_GUN = 30  # son 30 gunde her olcum; daha eskilerde gunde tek nokta (o gunun en dusugu)


def sifirlari_at(gecmis):
    """Gecmise yazilmis 0 TL olcumleri siler (ortalamayi ve en dusuk fiyati bozar); bos kalan seri kalkar."""
    for tablo in gecmis.values():
        for mk in tablo.values():
            for kod in list(mk):
                mk[kod] = [x for x in mk[kod] if (x[1] or 0) > 0]
                if not mk[kod]:
                    del mk[kod]
    return gecmis


def gecmis_kirp(seri, simdi):
    """Seriyi 75 gune kirpar; 30 gunden eski gunleri gunun en dusuk fiyatina indirir."""
    sinir = (simdi - timedelta(days=GECMIS_GUN)).strftime("%Y-%m-%d")
    sik = (simdi - timedelta(days=GECMIS_SIK_GUN)).strftime("%Y-%m-%d")
    yeni, gunluk = [], {}
    for z, f in seri:
        gun = z[:10]
        if gun < sinir:
            continue
        if gun < sik:
            if gun not in gunluk or f < gunluk[gun][1]:
                gunluk[gun] = [z, f]
        else:
            yeni.append([z, f])
    seri[:] = sorted(gunluk.values()) + yeni
ANORMAL_ORAN = 0.4  # onceki olcume gore %40'tan fazla degisim incelemeye isaretlenir

# Kaynaktaki market adini uygulamadaki market koduna cevirir.
MARKET_KODU = [
    ("a101", "a"), ("bim", "b"), ("sok", "s"), ("migrostoptan", "mgt"), ("migros", "m"),
    ("carrefour", "c"), ("tarim", "t"), ("tkk", "t"), ("hakmar", "k"),
    ("gratis", "g"), ("watsons", "w"), ("rossmann", "r"),
    ("trendyol", "ty"), ("hepsiburada", "hb"), ("amazon", "az"), ("n11", "n1"),
    ("getir", "gt"), ("ozdilek", "o"), ("file", "f"), ("yunus", "y"),
    ("bizim", "bt"), ("halkmar", "h"), ("duzpas", "d"),
    ("dermoeczan", "de"), ("zirhli", "zg"), ("ekol", "eg"), ("yiltas", "yt"), ("ozkurus", "oz"),
]


def sade(s):
    """Turkce harfleri sadelestirir, kucuk harfe cevirir."""
    s = (s or "").replace("İ", "i").replace("I", "ı").lower()
    s = s.replace("ı", "i")
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9,.]+", " ", s).strip()


def kelimeler(s):
    return [k for k in re.split(r"[ ,.]+", sade(s)) if k]


def market_kodu(ad, kelime_kelime=False):
    """kelime_kelime=True: serbest metinde yalniz tam kelime eslesmesi (or. 'file' != 'profile')."""
    a = sade(ad)
    for anahtar, kod in MARKET_KODU:
        if kelime_kelime:
            if re.search(r"\b" + anahtar + r"\b", a):
                return kod
        elif anahtar in a.replace(" ", ""):
            return kod
    return "x:" + (ad or "?").strip()


BIRIM = {"l": ("ml", 1000), "lt": ("ml", 1000), "litre": ("ml", 1000), "ml": ("ml", 1),
         "kg": ("g", 1000), "g": ("g", 1), "gr": ("g", 1), "adet": ("adet", 1), "lu": ("adet", 1),
         "rulo": ("adet", 1), "li": ("adet", 1), "yikama": ("yikama", 1), "yaprak": ("adet", 1)}


def miktarlar(s):
    """'36 Yikama 5.5 Kg' -> [('yikama', 36), ('g', 5500)]."""
    sonuc = []
    for m in re.finditer(r"(\d+(?:[.,]\d+)?)\s*(lt|litre|l|ml|kg|gr|g|adet|rulo|li|lu|yikama|yaprak)\b", sade(s)):
        tur, carpan = BIRIM[m.group(2)]
        sonuc.append((tur, round(float(m.group(1).replace(",", ".")) * carpan, 1)))
    return sonuc


def boyut_yaz(m):
    """('ml', 1500) -> '1,5 L'; ('g', 400) -> '400 g'; ('adet', 40) -> '40 adet'."""
    if not m:
        return None
    tur, d = m
    if tur in ("ml", "g") and d >= 1000:
        return f"{d / 1000:g}".replace(".", ",") + (" L" if tur == "ml" else " kg")
    return f"{d:g}".replace(".", ",") + {"ml": " ml", "g": " g", "adet": " adet", "yikama": " yıkama"}.get(tur, " " + tur)


def miktar(s):
    """'3,2 L' -> ('ml', 3200). Bulamazsa None."""
    m = miktarlar(s)
    return m[0] if m else None


GENEL_KELIME = {"the", "super", "cosmetic", "cosmetics", "men", "baby", "s"}


def puanla(urun, baslik, marka):
    """Aday urunun bizim urune uyumu. Uymazsa None, uyarsa (puan, boyut_farki, aday_miktari).
    boyut_farki: 0 = ayni boyut, >0 = goreli fark (yalniz boyut_kesin false ise kabul edilir)."""
    metin = " " + " ".join(kelimeler(baslik + " " + (marka or ""))) + " "
    marka_kel = [k for k in kelimeler(urun["marka"]) if k not in GENEL_KELIME and len(k) > 1]
    # Marka tam kelime olarak gecmeli ("omo" "domol" icinde sayilmaz)
    if marka_kel and not any((" " + k + " ") in metin for k in marka_kel):
        return None
    if coklu_paket(baslik, urun):  # set / iki boyutlu paket (or. '50 ml + total 50 ml')
        return None
    for z in urun.get("zorunlu", []):
        if not any(sade(alt) in metin for alt in z.split("|")):
            return None
    for h in urun.get("haric", []):
        # kisa kelimeler (or. "ar") yalniz tam kelime olarak; uzunlar kelime basi olarak aranir
        if (" " + sade(h) + " ") in metin or (len(h) > 3 and (" " + sade(h)) in metin):
            return None
    bizim = miktar(urun.get("boyut", ""))
    fark, onlarin = None, None
    for tur, deger in miktarlar(baslik):
        if bizim and tur == bizim[0]:
            onlarin = (tur, deger)
            fark = abs(bizim[1] - deger) / bizim[1] if bizim[1] else 1
            break
    if fark is not None and fark <= 0.03:
        fark = 0
    if fark and urun.get("boyut_kesin", True):
        return None
    ara = kelimeler(urun["ara"])
    oran = sum(1 for k in ara if k in metin) / max(1, len(ara))
    return round(oran + (0.2 if fark == 0 else 0), 3), (fark if fark is not None else 0.5), onlarin


def istek(url, veri=None, bekle_hatada=5, deneme=2, json_mu=True, kabul=None, ua=None):
    son = None
    for i in range(deneme):
        try:
            govde = json.dumps(veri).encode() if veri is not None else None
            r = urllib.request.Request(url, data=govde, headers={
                "User-Agent": ua or UA,
                **({"Content-Type": "application/json"} if govde else {}),  # govdesiz GET'te hatali baslik: tkkoop.com.tr reddediyor
                "Accept": kabul or ("application/json" if json_mu else "text/html,application/xhtml+xml,*/*;q=0.8"),
                "Accept-Language": "tr-TR,tr;q=0.9",
            })
            with urllib.request.urlopen(r, timeout=20) as yanit:
                ham = yanit.read()
                if ham[:2] == b"\x1f\x8b":  # Watsons site haritasi istenmese de gzip geliyor
                    ham = gzip.decompress(ham)
                ham = ham.decode("utf-8", "replace")
                return json.loads(ham) if json_mu else ham
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            son = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (403, 404):
                break
            time.sleep(bekle_hatada * (i + 1))
    raise RuntimeError(f"{url}: {son}")


# ---------------- Market Fiyati ----------------

def mf_fiyatlar(icerik, olcek=None, izinli=None):
    """Bir Market Fiyati urununun sube fiyatlarindan market basina en dusugu (yalniz sehrin subeleri)."""
    marketler = {}
    for d in icerik.get("productDepotInfoList", []) or []:
        if izinli is not None and d.get("depotId") not in izinli:
            continue
        kod = market_kodu(d.get("marketAdi") or d.get("depotName"))
        fiyat = d.get("price")
        if not isinstance(fiyat, (int, float)) or fiyat <= 0:
            continue
        if kod not in marketler or fiyat < marketler[kod].get("paket_fiyati", marketler[kod]["fiyat"]):
            v = {"fiyat": round(float(fiyat), 2), "sube": d.get("depotName"),
                 "birim_fiyat": d.get("unitPrice"), "zaman": d.get("indexTime"), "kaynak": "marketfiyati",
                 "kanal": "market"}
            if olcek:
                # Paket boyutu farkli: fiyati bizim boyuta gore olcekle (birim fiyat esitligi)
                v["paket_fiyati"] = v["fiyat"]
                v["fiyat"] = round(float(fiyat) * olcek, 2)
                v["farkli_boyut"] = icerik.get("refinedVolumeOrWeight") or True
                pm = miktar(str(icerik.get("refinedVolumeOrWeight") or "")) or miktar(icerik.get("title") or "")
                if pm:
                    v["paket_boyut"] = boyut_yaz(pm)
            marketler[kod] = v
    return marketler


def mf_baslik(c):
    baslik = c.get("title", "")
    if c.get("refinedVolumeOrWeight") and not miktar(baslik):
        baslik += " " + str(c["refinedVolumeOrWeight"])
    return baslik


SUBELER = {}  # sehir adi -> yakindaki sube (depot) kimlikleri, her calismada bir kez alinir


def mf_subeler(sehir):
    """Sehir merkezine yakin Market Fiyati subelerini getirir. Bunlar verilmezse API Istanbul subelerini dondurur."""
    if sehir["ad"] not in SUBELER:
        y = istek(f"{MF_API}/nearest", {"latitude": sehir["enlem"], "longitude": sehir["boylam"],
                                         "distance": sehir.get("mesafe_km", 15)})
        liste = y if isinstance(y, list) else (y or {}).get("content") or []
        SUBELER[sehir["ad"]] = [d.get("id") for d in liste if isinstance(d, dict) and d.get("id")]
        print(f"{sehir['ad']}: {len(SUBELER[sehir['ad']])} sube; ornek: " +
              ", ".join(str(d.get("sellerName") or d.get("name") or d.get("marketName") or d.get("id")) for d in liste[:5]), flush=True)
        time.sleep(MF_BEKLE)
    return SUBELER[sehir["ad"]]


def mf_konum(sehir):
    return {"latitude": sehir["enlem"], "longitude": sehir["boylam"],
            "distance": sehir.get("mesafe_km", 15), "depots": mf_subeler(sehir)}


def mf_ara(urun, sehir):
    konum = mf_konum(sehir)
    if not konum["depots"]:
        raise RuntimeError(f"{sehir['ad']} cevresinde Market Fiyati subesi bulunamadi")
    izinli = set(konum["depots"])
    icerik = {}
    sabit = None
    if urun.get("mf_id") or urun.get("barkod"):
        tur, kimlik = ("id", urun["mf_id"]) if urun.get("mf_id") else ("barcode", urun["barkod"])
        y = istek(f"{MF_API}/searchByIdentity", {"identity": kimlik, "identityType": tur, **konum})
        bulunan = (y or {}).get("content") or []
        if bulunan:
            sabit = bulunan[0]
            icerik[sabit.get("id")] = sabit
        time.sleep(MF_BEKLE)
    # Arama: once tam arama, sonra cesitleri yakalamak icin kisa arama (marka + ayirt edici kelimeler)
    aramalar = [urun.get("ara") or f"{urun['marka']} {urun.get('ad', '')}"]
    kisa = " ".join([urun["marka"]] + [z.split("|")[0] for z in urun.get("zorunlu", [])])
    if urun.get("zorunlu") and sade(kisa) != sade(aramalar[0]):
        aramalar.append(kisa)
    for i, kelime in enumerate(aramalar):
        if i:
            time.sleep(MF_BEKLE)
        y = istek(f"{MF_API}/search", {"keywords": kelime, "pages": 0, "size": 24, **konum})
        for c in (y or {}).get("content") or []:
            icerik.setdefault(c.get("id"), c)

    adaylar, cesit_adaylari = [], []
    for c in icerik.values():
        if not mf_fiyatlar(c, izinli=izinli):
            continue  # bu sehirdeki subelerde satilmiyor
        baslik = mf_baslik(c)
        if sabit is not None and c is sabit:
            p = (2.0, 0, miktar(baslik))
        else:
            p = puanla(urun, baslik, c.get("brand"))
        if p is not None and p[0] >= 0.5:
            adaylar.append((p, c))
        pc = p if p is not None else puanla(dict(urun, boyut_kesin=False), baslik, c.get("brand"))
        if pc is not None and pc[0] >= 0.5:
            cesit_adaylari.append((pc, c))
    if not adaylar:
        if os.environ.get("AYIKLA"):
            for c in list(icerik.values())[:4]:
                print(f"  aday {urun['id']}: {c.get('brand')} | {c.get('title')} | {c.get('refinedVolumeOrWeight')}", flush=True)
        return None
    # Once sabitlenmis (mf_id/barkod), sonra ayni boyut, en yakin boyut, en yuksek puan
    adaylar.sort(key=lambda x: (-(x[0][0] >= 2), x[0][1], -x[0][0]))
    (puan, fark, onlarin), en_iyi = adaylar[0]
    bizim = miktar(urun.get("boyut", ""))
    olcek = (bizim[1] / onlarin[1]) if (fark and bizim and onlarin and onlarin[1]) else None

    # Cesitler: ayni urunun diger boyutlari. Ayni boyut (%3 tolerans) tek kayit; ana urunle ayni olcu turu.
    ana_m = miktar(mf_baslik(en_iyi)) or miktar(urun.get("boyut", ""))
    cesitler = []
    for (pc, c) in sorted(cesit_adaylari, key=lambda x: (x[0][2] or ("", 0))[1]):
        m = miktar(mf_baslik(c))
        if not m or (ana_m and m[0] != ana_m[0]):
            continue
        mk = mf_fiyatlar(c, izinli=izinli)
        if not mk:
            continue
        ayni = next((x for x in cesitler if abs(x["miktar"][1] - m[1]) <= m[1] * 0.03), None)
        if ayni is None:
            ayni = {"baslik": c.get("title"), "mf_id": c.get("id"), "boyut": boyut_yaz(m), "miktar": list(m), "marketler": {}}
            cesitler.append(ayni)
        for k, v in mk.items():
            if k not in ayni["marketler"] or v["fiyat"] < ayni["marketler"][k]["fiyat"]:
                ayni["marketler"][k] = {"fiyat": v["fiyat"], "birim_fiyat": v["birim_fiyat"]}
        if len(cesitler) >= 8:
            break
    m_en = miktar(mf_baslik(en_iyi))
    return {"eslesen": en_iyi.get("title"), "mf_id": en_iyi.get("id"), "puan": puan,
            "miktar": list(m_en) if m_en else None,
            "farkli_boyut": bool(olcek), "marketler": mf_fiyatlar(en_iyi, olcek, izinli), "cesitler": cesitler}


BIRIM_ADI = {"ml": "L", "g": "kg", "adet": "adet", "yikama": "yıkama"}


def birim_tl(fiyat, m):
    """Paket fiyatini 1 L / 1 kg / 1 adet / 1 yikama fiyatina cevirir."""
    if not m or not m[1]:
        return None
    bolen = m[1] / 1000 if m[0] in ("ml", "g") else m[1]
    return round(fiyat / bolen, 2)


def mf_benzerler(urun, sehir, kendi_mf_idleri):
    """Ayni turdeki diger marka/urunler, birim fiyata gore en ucuzdan pahaliya (en cok 8)."""
    tur = urun.get("tur")
    if not tur:
        return []
    konum = mf_konum(sehir)
    izinli = set(konum["depots"])
    y = istek(f"{MF_API}/search", {"keywords": tur, "pages": 0, "size": 30, **konum})
    bizim = miktar(urun.get("boyut", ""))
    tur_kel = [k for k in kelimeler(tur) if len(k) > 2 and not k.isdigit() and k not in BIRIM]
    sonuc = []
    for c in (y or {}).get("content") or []:
        if c.get("id") in kendi_mf_idleri:
            continue
        baslik = mf_baslik(c)
        metin = " ".join(kelimeler(baslik))
        # Turun ana kelimelerinin cogu baslikta gecmeli (yanlis kategoriyi elemek icin)
        if tur_kel and sum(1 for k in tur_kel if k[:5] in metin) < max(1, len(tur_kel) - len(tur_kel) // 3):
            continue
        m = miktar(baslik)
        if bizim and m and m[0] != bizim[0]:
            continue
        mk = mf_fiyatlar(c, izinli=izinli)
        if not mk:
            continue
        kod, en = min(mk.items(), key=lambda x: x[1]["fiyat"])
        sonuc.append({"baslik": c.get("title"), "marka": c.get("brand"), "mf_id": c.get("id"),
                      "boyut": boyut_yaz(m),
                      "miktar": list(m) if m else None, "market": kod, "fiyat": en["fiyat"],
                      "birim_tl": birim_tl(en["fiyat"], m), "birim": BIRIM_ADI.get(m[0]) if m else None,
                      "market_sayisi": len(mk)})
    sonuc.sort(key=lambda x: (x["birim_tl"] is None, x["birim_tl"] or 0, x["fiyat"]))
    tekil = []
    for x in sonuc:  # ayni marka + ayni ad + ayni boyut (%3) tek kayit, en ucuzu kalir
        ad = sade(re.sub(r"\d+(?:[.,]\d+)?\s*(?:ml|l|lt|g|gr|kg|adet)\b.*$", "", x["baslik"] or "", flags=re.I))
        if any(sade(y["marka"] or "") == sade(x["marka"] or "") and y["_ad"] == ad and
               (x["miktar"] and y["miktar"] and abs(x["miktar"][1] - y["miktar"][1]) <= x["miktar"][1] * 0.03)
               for y in tekil):
            continue
        tekil.append(dict(x, _ad=ad))
    return [{k: v for k, v in x.items() if k != "_ad"} for x in tekil[:8]]


def kullanici_urunu(u):
    """Uygulamadan gelen urunu toplayicinin bicimine tamamlar."""
    u = dict(u)
    ad = " ".join(x for x in [u.get("ad"), u.get("cesit")] if x)
    u.setdefault("ad", ad)
    if not u.get("boyut") and u.get("miktar"):
        u["boyut"] = f"{u['miktar']} {u.get('birim') or ''}".strip()
    u.setdefault("ara", f"{u.get('marka', '')} {ad}".strip())
    u.setdefault("zorunlu", [])
    u.setdefault("boyut_kesin", False)
    u.setdefault("tur", u.get("ad_tur") or (u.get("ad") or ""))
    u["kullanici"] = True
    return u


# ---------------- akakce ----------------

FIYAT_RE = re.compile(r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*(?:TL|₺)")


def tl_sayi(s):
    return float(s.replace(".", "").replace(",", "."))


def akakce_coz(html):
    """akakce urun sayfasindan satici -> en dusuk fiyat cikarir."""
    sonuc = {}
    # Satici listesi: her <li> icinde bir satici adi (img alt / metin) ve bir fiyat bulunur.
    for parca in re.split(r"<li[\s>]", html):
        fiyatlar = FIYAT_RE.findall(re.sub(r"<[^>]+>", " ", parca))
        if not fiyatlar:
            continue
        kod = None
        for ad in re.findall(r'alt="([^"]{2,40})"', parca):
            k = market_kodu(ad)
            if not k.startswith("x:"):
                kod = k
                break
        if not kod:
            k = market_kodu(re.sub(r"<[^>]+>", " ", parca)[:400], kelime_kelime=True)
            kod = None if k.startswith("x:") else k
        if not kod:
            continue
        f = tl_sayi(fiyatlar[0])
        if f > 0 and (kod not in sonuc or f < sonuc[kod]["fiyat"]):
            sonuc[kod] = {"fiyat": round(f, 2), "kaynak": "akakce", "kanal": "online"}
    # Yedek: sayfadaki yapisal veri (en dusuk fiyat)
    if not sonuc:
        for blok in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', html, re.S):
            try:
                v = json.loads(blok)
            except ValueError:
                continue
            for o in (v if isinstance(v, list) else [v]):
                teklif = (o or {}).get("offers") or {}
                fiyat = teklif.get("lowPrice") or teklif.get("price")
                if fiyat:
                    sonuc["en_dusuk"] = {"fiyat": float(fiyat), "kaynak": "akakce"}
    return sonuc


def akakce_sayfa(html, urun):
    """akakce urun sayfasindan (1) 'Piyasa fiyatlari' satici satirlari {satici: fiyat},
    (2) 'Indirim brosurlerinden fiyatlar' satirlari [{market, fiyat, kalan, resim}], (3) sayfa basligi.
    Sayfa bizim urunle birebir uymuyorsa (marka/zorunlu/boyut/coklu paket) None."""
    bas = re.search(r'<meta property="og:title" content="([^"]{3,200})"', html) or re.search(r"<h1[^>]*>([^<]{3,200})</h1>", html)
    baslik = htmlmod.unescape(bas.group(1)).strip() if bas else ""
    baslik = re.sub(r"\s*(fiyatlar[ıi]|en ucuz).*$", "", baslik, flags=re.I)
    if not baslik or coklu_paket(baslik, urun) or puanla(dict(urun, boyut_kesin=True), baslik, "") is None:
        return None
    satici = {}
    blok = re.search(r"Piyasa fiyatlar[ıi].*?</ul>", html, re.S)
    for ad, fiyat in re.findall(r'alt="([^"]{2,40})"[^>]*/?>\s*</b>\s*([\d.]+(?:,\d{1,2})?)\s*<i>\s*TL\s*</i>', blok.group(0) if blok else ""):
        f = tl_sayi(fiyat + ("" if "," in fiyat else ",00"))
        if f > 0:
            satici[htmlmod.unescape(ad).strip()] = round(f, 2)
    brosur = []
    blok = re.search(r"İndirim broşürlerinden fiyatlar.*?</ul>", html, re.S)
    for parca in re.findall(r"<li>(.*?)</li>", blok.group(0) if blok else "", re.S):
        m = re.search(r"<i>\s*([^<]{2,40}?)\s*</i>\s*<i>\s*([^<]*?)\s*</i>\s*<span class=\"pt_v8\">\s*([\d.]+(?:,\d{1,2})?)\s*<i>", parca)
        if not m:
            continue
        resim = re.search(r'src="(https://cdn\.akakce\.com/_bro/[^"]+)"', parca)
        f = tl_sayi(m.group(3) + ("" if "," in m.group(3) else ",00"))
        if f > 0:
            brosur.append({"market": m.group(1).strip(), "kalan": m.group(2).strip(), "fiyat": round(f, 2),
                           "resim": resim.group(1) if resim else None})
    en_dusuk = None
    for blok in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            v = json.loads(blok)
        except ValueError:
            continue
        for o in (v if isinstance(v, list) else [v]):
            t = (o or {}).get("offers") if isinstance(o, dict) else None
            if isinstance(t, dict) and (t.get("lowPrice") or t.get("price")):
                try:
                    en_dusuk = float(t.get("lowPrice") or t.get("price"))
                except (TypeError, ValueError):
                    pass
    return {"baslik": baslik, "satici": satici, "brosur": brosur, "en_dusuk": en_dusuk}


def kalan_gun(metin, bugun):
    """'3 hafta kaldı' / '5 gün kaldı' / 'bugün son' -> bitis tarihi (YYYY-AA-GG) ya da None"""
    m = re.search(r"(\d+)\s*(gün|gun|hafta|ay)", metin or "", re.I)
    if m:
        n = int(m.group(1)) * {"gün": 1, "gun": 1, "hafta": 7, "ay": 30}[m.group(2).lower()]
        return (bugun + timedelta(days=n)).strftime("%Y-%m-%d")
    if re.search(r"bugün|son gün", metin or "", re.I):
        return bugun.strftime("%Y-%m-%d")
    return None


AKAKCE_LINK = re.compile(r'href="((?:https://www\.akakce\.com)?/[a-z0-9-]+/en-ucuz-[^"]+?,\d+\.html)"')


COKLU_RE = re.compile(r"\b\d+\s*x\s*\d|\bx\s*\d+\s*adet\b|\b\d+\s*adet\b|\bset[i]?\b|\bpaket\b|\bavantaj", re.I)


def coklu_paket(baslik, urun):
    """Baslik coklu paket/set ise ve bizim urun oyle degilse True (or. '3 x 85 ml', '500 ml x 2 adet', 'seti')."""
    bizim = sade(f"{urun.get('ad', '')} {urun.get('boyut', '')}")
    b = sade(baslik).replace("-", " ")
    b = re.sub(r"\b(\d+) (\d{1,3}) (lt|l|kg|gr|g|ml)\b", r"\1,\2 \3", b)  # adres adinda '1-44-lt' = 1,44 lt
    if COKLU_RE.search(b) and not COKLU_RE.search(bizim):
        return True
    # Iki farkli boyut yaziyorsa (or. '85 ml + 10 ml') paket/hediyeli set
    farkli = []
    for t, v in miktarlar(b):
        if t != "yikama" and not any(t == t2 and abs(v - v2) <= 0.03 * max(v, v2) for t2, v2 in farkli):
            farkli.append((t, v))
    return len(farkli) > 1 and len(miktarlar(bizim)) <= 1


def akakce_bul(urun):
    """akakce aramasinda urune uyan ilk urun sayfasinin adresi (yoksa "")."""
    q = urllib.parse.quote_plus(sade(f"{urun['marka']} {urun.get('ad', '')} {urun.get('boyut', '')}"))
    html = istek(f"https://www.akakce.com/arama/?q={q}", json_mu=False, bekle_hatada=60, deneme=1)
    for yol in dict.fromkeys(AKAKCE_LINK.findall(html)):
        ad = yol.rsplit("/", 1)[-1].replace("en-ucuz-", "").split(",")[0].replace("-fiyati", "")
        # Adres icin boyut birebir tutmali (paket/set sayfalarini elemek icin)
        ad = ad.replace("-", " ")
        if coklu_paket(ad, urun):
            continue
        if puanla(dict(urun, ara=urun.get("ara") or urun["marka"], boyut_kesin=True), ad, "") is not None:
            return yol if yol.startswith("http") else "https://www.akakce.com" + yol
    return ""


# ---------------- Kozmetik magaza siteleri (site haritasi + urun sayfasi) ----------------
# Arama sayfalari robots.txt ile yasak; site haritasi ve urun sayfalari serbest. Bu yuzden urun adresleri
# site haritasindan eslestirilir, fiyat urun sayfasindaki yapisal veriden (schema.org Product) okunur.
MAGAZA_SITELERI = {
    # bolum "online": kozmetik zincirleri (Market Fiyati'nda yok); "site": marketin kendi online sitesi
    "g": {"ad": "Gratis", "alan": "gratis.com", "bolum": "online",
          "haritalar": ["https://www.gratis.com/sitemap/Product-tr-TRY.xml"], "urun_deseni": r"-p-\d+$"},
    "r": {"ad": "Rossmann", "alan": "rossmann.com.tr", "bolum": "online",
          "haritalar": ["https://www.rossmann.com.tr/media/sitemap/sitemap.xml"],
          "urun_deseni": r"\.html$|/[a-z0-9-]+-p\d+$|^https://www\.rossmann\.com\.tr/[a-z0-9-]+$"},
    "m": {"ad": "Migros", "alan": "migros.com.tr", "bolum": "site",
          "haritalar": ["https://www.migros.com.tr/hermes/api/sitemaps/sitemap.xml"], "alt_filtre": r"sitemap-products-",
          "urun_deseni": r"-p-[0-9a-f]+$"},
    "s": {"ad": "ŞOK", "alan": "sokmarket.com.tr", "bolum": "site",
          "haritalar": ["https://www.sokmarket.com.tr/sitemap/market-product_1.xml",
                        "https://www.sokmarket.com.tr/sitemap/ekstra-product_1.xml"], "urun_deseni": r"-p-\d+$"},
    "o": {"ad": "Özdilekteyim", "alan": "ozdilekteyim.com", "bolum": "site",
          "haritalar": ["https://www.ozdilekteyim.com/medias2/sitemap.xml"], "alt_filtre": r"product-",
          "urun_deseni": r"ozdilekteyim\.com/(?:market|magaza)/",
          # Gusto Market (/market/) urun sayfalari cogu zaman bos geliyor; kategori sayfalari fiyatlariyla dolu
          "ua": UA_UYUMLU,
          "kategori_haritasi": "https://www.ozdilekteyim.com/medias2/category-tr-try.xml",
          "kategori_kabul": r"ozdilekteyim\.com/market/(?!kampanya/)[a-z0-9-]+$"},
    # Hakmar Express (Duzce'de magazasi yok; online teslimat kapsami dogrulanmadi): tam online market; robots urun sayfalarina izin veriyor (/arama ve /api/ yasak)
    "k": {"ad": "Hakmar Express", "alan": "hakmarexpress.com.tr", "bolum": "site",
          "haritalar": ["https://www.hakmarexpress.com.tr/sitemap.xml"],
          "urun_deseni": r"-\d{6,8}(?:-[0-9a-f]{6})?-p$"},
    # Migros Toptan: site haritasi yok (404); urun adresleri kategori sayfalarindan (ItemList) toplanir
    "mgt": {"ad": "Migros Toptan", "alan": "toptan.migros.com.tr", "bolum": "site", "haritalar": [],
            "kategori_kok": "https://toptan.migros.com.tr/", "kategori_deseni": r'href="(/[a-z0-9-]+-cs-\d+-\d+)"',
            "urun_deseni": r"-s?c?p-\d+$"},
    # Dermoeczanem: dermokozmetik; robots her seye izin veriyor (ajax.php haric)
    "de": {"ad": "Dermoeczanem", "alan": "dermoeczanem.com", "bolum": "online",
           "haritalar": ["https://www.dermoeczanem.com/xml/sitemap/product.xml"],
           "urun_deseni": r"^https://www\.dermoeczanem\.com/[a-z0-9-]+$"},
    "bt": {"ad": "Bizim Toptan", "alan": "bizimtoptan.com.tr", "bolum": "site",
           "haritalar": ["https://www.bizimtoptan.com.tr/common/sitemapxmlbytype?type=Products"],
           "urun_deseni": r"^https://www\.bizimtoptan\.com\.tr/[a-z0-9-]+$"},
    # Watsons: 13 Ara'da 403 veriyordu, 29 Ara'da robots.txt ve site haritasi acildi (gzip gelir)
    "w": {"ad": "Watsons", "alan": "watsons.com.tr", "bolum": "online",
          "haritalar": ["https://www.watsons.com.tr/api/v2/wtctr/sitemaps/Product-tr_TR-TRY"],
          "urun_deseni": r"/p/(?:BP_)?\d+$"},
    # Yiltas (Bolu + Duzce D-100 magazasi; yapi market + supermarket bolumu): IdeaSoft altyapili online
    # magaza, robots her seye izin veriyor. Fiyat urun sayfasindaki pageParams'tan (salePrice, KDV dahil).
    "yt": {"ad": "Yıltaş", "alan": "yiltas.com", "bolum": "site",
           "haritalar": ["https://www.yiltas.com/sitemap.xml"], "alt_filtre": r"sitemap_product_",
           "urun_deseni": r"^https://www\.yiltas\.com/urun/"},
}
# A101 ("Just a moment" JS sinavi) ve CarrefourSA ("Sorry, you have been blocked") Cloudflare ile sunucu
# istemcilerini engelliyor (robots.txt A101'de urun sayfalarina izin veriyor);
# Watsons bazi turlarda 403. Engel asilmaya
# calisilmaz. BIM'in online magazasi yok, yalniz aktuel urunler sayfasi var (bim_aktuel). Tarim Kredi'nin
# sitesinde yalniz haftalik kampanya sayfasi fiyatli (brosur_siteleri_topla). Bunlar icin brosur, Instagram ve
# destekleyici Market Fiyati.
MARKET_ALANI = {"a": "a101.com.tr", "b": "bim.com.tr", "s": "sokmarket.com.tr", "m": "migros.com.tr",
                "c": "carrefoursa.com", "t": "tarimkredi.org.tr", "k": "hakmarexpress.com.tr",
                "g": "gratis.com", "r": "rossmann.com.tr", "o": "ozdilekteyim.com",
                "bt": "bizimtoptan.com.tr", "y": "yunusonline.com", "yt": "yiltas.com"}
SITE_BEKLE = float(os.environ.get("SITE_BEKLE", "3"))


KABUK_BEKLE = float(os.environ.get("KABUK_BEKLE", "60"))  # saniye, bos gelen sayfalar yeniden denenmeden once
KATEGORI_EN_COK = 20  # bir turda acilacak en cok kategori sayfasi
KABUK_DENEME = 1  # 29 Ara denemesi: 1. tekrar 1 sayfa kurtardi, 2. ve 3. tekrar hic


def son_fiyat(onceki, site, kod, uid, gun=3):
    """Bu tur okunamayan urunun ayni siteden son 'gun' gun icinde okunan fiyati ("eski" isaretli) ya da None."""
    v = (onceki.get(site["bolum"], {}).get(uid) or {}).get(kod)
    sinir = (datetime.now(TR) - timedelta(days=gun)).strftime("%Y-%m-%dT%H:%M")
    if v and (v.get("fiyat") or 0) > 0 and v.get("kaynak") == site["alan"] and (v.get("toplandi") or "") >= sinir:
        return dict(v, eski=True, durum="erisilemedi")
    return None


def bos_kabuk(html):
    """Icerigi tarayicida dolan bos sayfa iskeleti (yapisal veri ve fiyat yok)."""
    return "enable JavaScript" in html and "ld+json" not in html and not FIYAT_RE.search(html)


def _govde(ad):
    """Adres adindaki kelimelerin govdeleri: 'toz-camasir-deterjani2' -> ['toz', 'camas', 'deter']"""
    return [k[:5] for k in re.findall(r"[a-z]{3,}", sade(ad)) if k not in ("diger", "urunleri", "urunler", "cesitleri", "malzemeleri", "suyu", "beyaz", "ozel")]


def kategori_sec(urun, adres, kategoriler, en_cok=6):
    """Urunun bulunabilecegi kategori sayfalari: adindaki kelimeleri urun adresinde ya da turunde gecenler."""
    u = set(_govde(adres.rstrip("/").rsplit("/", 1)[-1])) | set(_govde(f"{urun.get('ad', '')} {urun.get('tur', '')}"))
    puanli = []
    for k in kategoriler:
        g = _govde(k.rsplit("/", 1)[-1])
        ortak = sum(1 for x in g if x in u)
        if ortak:
            puanli.append((-ortak, -ortak / len(g), k))
    return [k for _, _, k in sorted(puanli)[:en_cok]]


def kategori_urunleri(html, kok):
    """Ozdilek kategori sayfasindaki urun kartlari: {adres: magaza_sayfasi ile ayni bicimde kayit}"""
    sonuc = {}
    for kart in re.split(r"<ozd-custom-product-grid-item\b", html)[1:]:
        ad = re.search(r'<h3[^>]*>\s*(?:<!---->)*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', kart, re.S)
        fiyat = re.search(r'class="current-price[^"]*"[^>]*>\s*' + FIYAT_RE.pattern, kart)
        if not ad or not fiyat or not (tl_sayi(fiyat.group(1)) or 0) > 0:
            continue
        r = {"fiyat": tl_sayi(fiyat.group(1)), "baslik": htmlmod.unescape(re.sub(r"<[^>]+>", "", ad.group(2))).strip(),
             "stok": True if "Sepete Ekle" in kart else None, "barkod": None, "firsatlar": []}
        blok = kart[ad.end():fiyat.start()]
        eski = [tl_sayi(f) for f in FIYAT_RE.findall(blok)]
        if eski and max(eski) > r["fiyat"]:
            r["liste_fiyati"] = max(eski)
        sonuc[urllib.parse.urljoin(kok, ad.group(1))] = r
    return sonuc


def kategoriden_oku(site, bekleyen):
    """Urun sayfasi bos gelenleri kategori sayfasindan okur. bekleyen: [(urun, adres)] -> {adres: kayit}"""
    kok = "https://www." + site["alan"]
    kategoriler = [k for k in site_haritasi(site["kategori_haritasi"]) if re.search(site["kategori_kabul"], k)]
    bulunan, okunan = {}, set()
    for u, adres in bekleyen:
        for k in kategori_sec(u, adres, kategoriler):
            if adres in bulunan or len(okunan) >= KATEGORI_EN_COK:
                break
            if k in okunan:
                continue
            okunan.add(k)
            time.sleep(SITE_BEKLE)
            try:
                bulunan.update(kategori_urunleri(istek(k, json_mu=False, bekle_hatada=10, deneme=1, ua=site.get("ua")), kok))
            except Exception as e:
                print(f"{site['ad']} kategori hatasi {k}: {e}"[:200], flush=True)
                if "HTTP Error 403" in str(e):
                    return bulunan
    print(f"{site['ad']}: {len(okunan)} kategori sayfasindan {len(bulunan)} urun fiyati okundu", flush=True)
    return bulunan


def site_haritasi(url, derinlik=0, alt_filtre=None):
    xml = istek(url, json_mu=False, bekle_hatada=10, deneme=2, kabul="application/xml,text/xml,*/*")
    loclar = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", xml)
    if "<sitemapindex" in xml and derinlik < 2:
        sonuc = []
        for alt in [l for l in loclar if not alt_filtre or re.search(alt_filtre, l)][:40]:
            try:
                sonuc += site_haritasi(alt, derinlik + 1, alt_filtre)
            except Exception as e:
                print(f"site haritasi hatasi {alt}: {e}"[:200], flush=True)
            time.sleep(1)
        return sonuc
    return loclar


def magaza_eslestir(urun, adresler):
    """Site haritasindaki adres adlarindan urune uyanlar: (puan, boyut_farki, adres), en iyisi once."""
    adaylar = []
    for adres in adresler:
        ad = re.sub(r"/p/[A-Za-z0-9_]+$", "", adres.rstrip("/")).rsplit("/", 1)[-1]  # Watsons: /urun-adi/p/BP_123
        ad = re.sub(r"-p-?\d+$|\.html$|-\d{9,}[a-z0-9]*$", "", ad).replace("-", " ")
        p = puanla(urun, ad, "")
        if p is not None and p[0] >= 0.6:
            adaylar.append((p[1], -p[0], adres))
    adaylar.sort()
    return adaylar


FIRSAT_RE = re.compile(
    r"((?:sepette|money(?:\s*kart)?\s*ile|kart(?:'?l[ıi])?\s*ile|hafta\s*sonu(?:na)?\s*(?:özel)?|kampanya\s*fiyat[ıi]|"
    r"2\.?\s*[üu]r[üu]ne?|[0-9]+\s*al\s*[0-9]+\s*öde|üye(?:lere)?\s*özel)[^<>]{0,50}?)"
    r"(\d{1,3}(?:\.\d{3})*,\d{2})\s*(?:TL|₺)", re.I)


def firsat_metinleri(html, fiyat):
    """Urun sayfasinin ust kismindaki 'Sepette 89,90 TL', 'Money ile ...', 'Kart ile ...' gibi ikinci fiyatlar."""
    bas = html.find("<h1")
    if bas < 0:
        return []
    metin = re.sub(r"<[^>]+>", " ", html[bas:bas + 25000])
    metin = re.sub(r"\s+", " ", metin)
    sonuc, gorulen = [], set()
    for kosul, f in FIRSAT_RE.findall(metin):
        deger = tl_sayi(f)
        if not (0 < deger < fiyat) or deger < fiyat * 0.2 or deger in gorulen:
            continue
        gorulen.add(deger)
        k = kosul.strip().lower()
        tur = ("sepette" if "sepette" in k else "kart" if ("kart" in k or "money" in k or "üye" in k)
               else "hafta_sonu" if "hafta" in k else "coklu_alim" if ("al" in k and "öde" in k) or "ürün" in k
               else "kampanya")
        sonuc.append({"fiyat": deger, "tur": tur, "kosul": kosul.strip()[:60]})
    return sonuc[:3]


def magaza_sayfasi(html):
    """Urun sayfasindan fiyat, stok, ad, (varsa) kart/kampanya fiyati ve diger ikinci fiyatlar."""
    r = _magaza_sayfasi(html)
    if r and not r["fiyat"] > 0:
        return None  # satista olmayan urunde site 0 TL yaziyor (Migros Toptan): fiyat degil, okunmamis sayilir
    if r and r.get("baslik"):
        r["baslik"] = htmlmod.unescape(htmlmod.unescape(r["baslik"])).strip()
    if r:
        r["firsatlar"] = firsat_metinleri(html, r["fiyat"])
    return r


def _magaza_sayfasi(html):
    for blok in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', html, re.S):
        try:
            v = json.loads(blok)
        except ValueError:
            continue
        for o in (v if isinstance(v, list) else v.get("@graph", [v]) if isinstance(v, dict) else []):
            if not isinstance(o, dict) or o.get("@type") not in ("Product", "ProductGroup"):
                continue
            teklif = o.get("offers") or {}
            if not teklif and o.get("hasVariant"):
                ilk = o["hasVariant"][0] if isinstance(o["hasVariant"], list) and o["hasVariant"] else {}
                teklif = (ilk or {}).get("offers") or {}
            if isinstance(teklif, list):
                teklif = teklif[0] if teklif else {}
            try:
                fiyat = float(teklif.get("price") or teklif.get("lowPrice"))
            except (TypeError, ValueError):
                continue
            sonuc = {"fiyat": round(fiyat, 2), "baslik": o.get("name"),
                     "stok": None if not teklif.get("availability") else "instock" in str(teklif.get("availability")).lower(),
                     "barkod": o.get("gtin13") or o.get("gtin") or None}
            # Kart/kampanya fiyati: yalniz bu urunun fiyat blogunda (normalPrice = sayfa fiyati) aranir
            blok = re.search(r'(?:normalPrice|discountedPrice)\\?"\s*:\s*' + str(round(fiyat * 100)) + r'\b(.{0,600})', html, re.S)
            ic = blok.group(1) if blok else ""
            kart = re.search(r'promotionPrice\\?"\s*:\s*(\d+)', ic)
            metin = re.search(r'discountedText\\?"\s*:\s*\\?"([^"\\]{2,40})', ic)
            if kart and 0 < int(kart.group(1)) / 100 < fiyat:
                sonuc["kart_fiyati"] = int(kart.group(1)) / 100
                sonuc["kart_kosulu"] = metin.group(1) if metin else "uyelik/kampanya kosullu"
            return sonuc
    # SOK: sayfaya gomulu veri ("prices":{"discounted":{"value":299,...},"original":{"value":...}})
    m = re.search(r'prices\\?"\s*:\s*\{\\?"discounted\\?"\s*:\s*\{\\?"value\\?"\s*:\s*([\d.]+)(.{0,300})', html, re.S)
    if m:
        sonuc = {"fiyat": round(float(m.group(1)), 2), "baslik": None, "stok": None, "barkod": None}
        org = re.search(r'original\\?"\s*:\s*\{\\?"value\\?"\s*:\s*([\d.]+)', m.group(2))
        if org and float(org.group(1)) > sonuc["fiyat"]:
            sonuc["liste_fiyati"] = float(org.group(1))
        stok = re.search(r'hasStock\\?"\s*:\s*(true|false)', html)
        if stok:
            sonuc["stok"] = stok.group(1) == "true"
        bas = re.search(r'<h1[^>]*>([^<]{3,150})</h1>', html)
        sonuc["baslik"] = bas.group(1).strip() if bas else None
        return sonuc
    # Bizim Toptan: sayfaya gomulu ProductDataLayer {"id","name","price"} (+ oldPrice/specialPrice)
    m = re.search(r'"ProductDataLayer"\s*:\s*\[\{"id":"\d+","name":"([^"]{3,200})","price":([\d.]+)', html)
    if m and float(m.group(2)) > 0:
        sonuc = {"fiyat": round(float(m.group(2)), 2), "baslik": htmlmod.unescape(m.group(1)), "stok": None, "barkod": None}
        eski = re.search(r'"oldPrice":([\d.]+)', html)
        if eski and float(eski.group(1)) > sonuc["fiyat"]:
            sonuc["liste_fiyati"] = float(eski.group(1))
        return sonuc
    # IdeaSoft (Yiltas): pageParams = {product: {fullName, discountWithCurrency, priceWithCurrency, quantity, salePrice, tax}}
    m = re.search(r'pageParams\s*=\s*\{product:\s*\{(.{0,1500}?)\}\};', html, re.S)
    if m:
        ic = m.group(1)
        satis = re.search(r'salePrice:\s*([\d.]+)', ic)
        if satis and float(satis.group(1)) > 0:
            ad = re.search(r'fullName:\s*"([^"]{3,200})"', ic)
            adet = re.search(r'quantity:\s*(-?[\d.]+)', ic)
            sonuc = {"fiyat": round(float(satis.group(1)), 2), "baslik": ad.group(1) if ad else None,
                     "stok": (float(adet.group(1)) > 0) if adet else None, "barkod": None}
            return sonuc
    # Genel: sayfadaki yapisal veride ilk TRY fiyati (Migros)
    m = re.search(r'"price"\s*:\s*"?([\d.]+)"?\s*,\s*"priceCurrency"\s*:\s*"TRY"', html)
    if m and float(m.group(1)) > 0:
        bas = re.search(r'<meta property="og:title" content="([^"]{3,150})"', html)
        return {"fiyat": round(float(m.group(1)), 2), "baslik": bas.group(1) if bas else None, "stok": None, "barkod": None}
    return None


def kullanici_siteleri():
    """siteler-kullanici.json: uygulamanin Ayarlar'indan eklenen siteler (Worker POST /site yazar).
    Bilinen magazalar gibi okunur: site haritasindaki urun adresleri eslestirilir, fiyat urun sayfasindaki
    yapisal veriden alinir. Site haritasi robots.txt'den bulunur. Engelleyen siteler durum'da hata olarak gorunur."""
    sonuc = {}
    # zirhlitoptanmarket.com'da urun sayfasi yok, yalniz katalog var; onu market_kataloglari okuyor
    bilinen = {v["alan"] for v in MAGAZA_SITELERI.values()} | {"zirhlitoptanmarket.com"}
    for x in oku(os.path.join(KOK, "siteler-kullanici.json"), {}).get("siteler", []):
        if not isinstance(x, dict):
            continue
        alan = re.sub(r"^https?://", "", str(x.get("adres") or "")).split("/")[0].lower()
        kod = str(x.get("kod") or "")
        if not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", alan) or not re.match(r"^x[a-z0-9]{1,12}$", kod) or kod in MAGAZA_SITELERI:
            continue
        if any(alan.endswith(b) for b in bilinen):
            continue
        sonuc[kod] = {"ad": str(x.get("ad") or alan)[:40], "alan": alan[4:] if alan.startswith("www.") else alan,
                      "bolum": "site", "haritalar": [], "urun_deseni": r".", "kok": "https://" + alan, "kullanici": True}
    return sonuc


def haritalari_bul(kok):
    try:
        rb = istek(kok + "/robots.txt", json_mu=False, deneme=1, kabul="text/plain,*/*")
        sm = re.findall(r"(?im)^sitemap:\s*(\S+)", rb)
    except Exception:
        sm = []
    return sm[:4] or [kok + "/sitemap.xml"]


def kategori_adresleri(site):
    """Site haritasi olmayan siteler: ana sayfadaki kategori sayfalarindan urun adresleri (her kategorinin ilk sayfasi)."""
    kok = site["kategori_kok"].rstrip("/")
    ana = istek(kok + "/", json_mu=False, bekle_hatada=10, deneme=2)
    kategoriler = list(dict.fromkeys(re.findall(site["kategori_deseni"], ana)))[:120]
    adresler = re.findall(r'href="(/[a-z0-9-]+-s?c?p-\d+)"', ana)
    for i, k in enumerate(kategoriler):
        if i:
            time.sleep(1.5)
        try:
            h = istek(kok + k, json_mu=False, bekle_hatada=10, deneme=1)
        except Exception as e:
            print(f"{site['ad']} kategori hatasi {k}: {e}"[:200], flush=True)
            continue
        adresler += re.findall(r'"Url"\s*:\s*"(/[a-z0-9-]+-p-\d+)"', h) + re.findall(r'href="(/[a-z0-9-]+-s?c?p-\d+)"', h)
    print(f"{site['ad']}: {len(kategoriler)} kategori sayfasi okundu", flush=True)
    return [kok + a.replace("-scp-", "-p-") for a in dict.fromkeys(adresler)]


def magaza_topla(urunler, cikti, durum, onceki, adres_onbellek, zaman=None, secilen=None):
    siteler = dict(MAGAZA_SITELERI)
    siteler.update(kullanici_siteleri())
    for kod, site in siteler.items():
        if not gruplar.taranir(kod, secilen):
            continue
        kaynak = site["ad"].lower()
        d = durum.setdefault(kaynak, {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []})
        if site.get("kullanici"):
            d["kullanici_sitesi"] = site["alan"]
        try:
            adresler = []
            if site.get("kok"):
                site["haritalar"] = haritalari_bul(site["kok"])
            if site.get("kategori_kok"):
                adresler += kategori_adresleri(site)
            for h in site["haritalar"]:
                adresler += site_haritasi(h, alt_filtre=site.get("alt_filtre"))
            adresler = [a for a in dict.fromkeys(adresler) if re.search(site["urun_deseni"], a)]
            print(f"{site['ad']}: site haritasinda {len(adresler)} urun adresi", flush=True)
        except Exception as e:
            d["hata"] += 1
            d["hatalar"].append(f"site haritasi: {e}"[:200])
            print(f"{site['ad']} site haritasi alinamadi: {e}"[:200], flush=True)
            # Site bu tur kapali: son 3 gunde okunan fiyatlar "eski" isaretiyle korunur, magaza listeden kaybolmaz
            for u in urunler:
                eski = son_fiyat(onceki, site, kod, u["id"])
                if eski:
                    cikti[site["bolum"]].setdefault(u["id"], {})[kod] = eski
            continue
        if not adresler:
            continue
        engel = 0  # art arda 403: site otomatik okumayi kapatmis, bu tur israr edilmez
        # Bos kabuk donen sayfalar (Ozdilek bazen icerigi hazirlamadan yanitliyor) listenin sonunda yeniden denenir;
        # hemen denemek ise yaramaz, ayni bos sayfa onbellekten gelir.
        sira, son_gecis, bos_gelen, kategoriden = [(u, 0) for u in urunler], 0, [], {}
        for u, gecis in sira:  # donerken sonuna ekleme yapilir
            if gecis > son_gecis:
                son_gecis = gecis
                print(f"{site['ad']}: bos gelen sayfalar icin {KABUK_BEKLE:g} sn sonra {gecis}. yeniden deneme", flush=True)
                time.sleep(KABUK_BEKLE)
                if site.get("kategori_haritasi") and gecis == 1:
                    try:
                        kategoriden = kategoriden_oku(site, bos_gelen)
                    except Exception as e:
                        print(f"{site['ad']} kategori haritasi alinamadi: {e}"[:200], flush=True)
            eslesme = magaza_eslestir(u, adresler)
            if not eslesme:
                d["bulunamadi"] += 1
                cikti["bulunamadi"].setdefault(u["id"], {})[kaynak] = "sitede uyan urun yok"
                continue
            fark, eksi_puan, adres = eslesme[0]
            try:
                if engel >= 3:
                    raise RuntimeError("site bu tur engelledi (403), atlandi")
                if adres in kategoriden:
                    html, r = "", dict(kategoriden[adres])
                else:
                    html = istek(adres, json_mu=False, bekle_hatada=10, deneme=2, ua=site.get("ua"))
                    r = magaza_sayfasi(html)
                engel = 0
            except Exception as e:
                engel += "HTTP Error 403" in str(e)
                d["hata"] += 1
                if len(d["hatalar"]) < 10:
                    d["hatalar"].append(f"{u['id']}: {e}"[:200])
                eski = son_fiyat(onceki, site, kod, u["id"])
                if eski:
                    cikti[site["bolum"]].setdefault(u["id"], {})[kod] = eski
                time.sleep(0 if engel >= 3 else SITE_BEKLE)
                continue
            time.sleep(SITE_BEKLE)
            if not r and bos_kabuk(html):
                if gecis < KABUK_DENEME:
                    bos_gelen.append((u, adres))
                    sira.append((u, gecis + 1))
                    continue
                d["hata"] += 1
                if len(d["hatalar"]) < 10:
                    d["hatalar"].append(f"{u['id']}: sayfa bos geldi (site icerigi hazirlamadi)")
                eski = son_fiyat(onceki, site, kod, u["id"])
                if eski:
                    cikti[site["bolum"]].setdefault(u["id"], {})[kod] = eski
                else:
                    cikti["bulunamadi"].setdefault(u["id"], {})[kaynak] = "sayfa bos geldi, sonraki turda denenecek"
                continue
            if not r:
                d["bulunamadi"] += 1
                cikti["bulunamadi"].setdefault(u["id"], {})[kaynak] = "urun sayfasinda fiyat okunamadi"
                continue
            # Sayfadaki urun adi da urune uymali (adres adi yaniltici olabilir)
            if r.get("baslik") and puanla(dict(u, boyut_kesin=False), r["baslik"], "") is None:
                d["bulunamadi"] += 1
                cikti["bulunamadi"].setdefault(u["id"], {})[kaynak] = f"sayfadaki urun uymadi: {r['baslik'][:60]}"
                print(f"{site['ad']} {u['id']}: sayfa uymadi ({r['baslik'][:60]})", flush=True)
                continue
            d["basarili"] += 1
            bizim = miktar(u.get("boyut", ""))
            onlarin = miktar(r.get("baslik") or adres.replace("-", " "))
            v = {"fiyat": r["fiyat"], "kaynak": site["alan"], "kanal": "online", "url": adres,
                 "baslik": r.get("baslik"), "stok": r.get("stok"),
                 "guven": "yuksek" if fark == 0 and u.get("zorunlu") else "orta"}
            for k in ("kart_fiyati", "kart_kosulu", "liste_fiyati"):
                if r.get(k):
                    v[k] = r[k]
            if fark and bizim and onlarin and bizim[0] == onlarin[0] and onlarin[1]:
                v["paket_fiyati"] = v["fiyat"]
                v["fiyat"] = round(v["fiyat"] * bizim[1] / onlarin[1], 2)
                v["farkli_boyut"] = f"{onlarin[1]:g} {onlarin[0]}"
                v["paket_boyut"] = boyut_yaz(onlarin)
            cikti[site["bolum"]].setdefault(u["id"], {})[kod] = v
            normal = v.get("paket_fiyati") or r["fiyat"]
            adaylar = []
            if r.get("kart_fiyati"):
                adaylar.append({"fiyat": r["kart_fiyati"], "tur": "kart", "kosul": r.get("kart_kosulu") or "Kart ile"})
            if r.get("liste_fiyati"):
                adaylar.append({"fiyat": r["fiyat"], "tur": "indirim", "kosul": f"İndirimli (liste {r['liste_fiyati']:.2f} TL)",
                                "normal": r["liste_fiyati"]})
            adaylar += r.get("firsatlar") or []
            gor = set()
            for f in adaylar:
                if f["fiyat"] in gor:
                    continue
                gor.add(f["fiyat"])
                n = f.get("normal") or normal
                cikti["firsatlar"].append({"urun": u["id"], "market": kod, "kaynak": site["alan"], "url": adres,
                                           "baslik": r.get("baslik"), "normal_fiyat": n, "firsat_fiyati": f["fiyat"],
                                           "indirim_yuzde": round((1 - f["fiyat"] / n) * 100) if n else None,
                                           "tur": f["tur"], "kosul": f["kosul"], "toplandi": zaman,
                                           "bitis": None, "dogrulama": "sayfadan okundu"})
            print(f"{site['ad']} {u['id']}: {r.get('baslik')} -> {r['fiyat']} TL" +
                  (f" (kart {r['kart_fiyati']})" if r.get("kart_fiyati") else ""), flush=True)


# ---------------- BIM aktuel urunler (bim.com.tr, kendi sitesi) ----------------
# BIM'in online magazasi yok; kendi sitesinde yalniz aktuel (donemlik) urunler fiyatiyla yayimlaniyor.
# robots.txt her seye izin veriyor. Sayfadaki her donem sekmesi (or. "12-18 Aralık", "16 Aralık Çarşamba",
# "01-31 Aralık") ayri bir brosur gibi okunur ve katalog.katalog_firsatlari ile takip edilen urunlere eslenir.
BIM_AKTUEL = "https://www.bim.com.tr/Categories/100/aktuel-urunler.aspx"
AYLAR = {"ocak": 1, "şubat": 2, "mart": 3, "nisan": 4, "mayıs": 5, "haziran": 6, "temmuz": 7,
         "ağustos": 8, "eylül": 9, "ekim": 10, "kasım": 11, "aralık": 12}


def bim_tarihleri(etiket, bugun):
    """'12-18 Aralık' -> (2026-12-12, 2026-12-18); '28 Kasım - 4 Aralık'; '16 Aralık Çarşamba' -> (2026-12-16, None)."""
    m = re.search(r"(\d{1,2})\s*([A-Za-zÇĞİÖŞÜçğıöşü]+)?(?:\s*[-–]\s*(\d{1,2}))?\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)", etiket or "")
    if not m:
        return None, None

    def tarih(gun, ay_adi):
        ay = AYLAR.get((ay_adi or "").replace("I", "ı").replace("İ", "i").lower())
        if not ay:
            return None
        yil = bugun.year + (1 if ay < bugun.month - 6 else -1 if ay > bugun.month + 6 else 0)
        try:
            return datetime(yil, ay, int(gun)).strftime("%Y-%m-%d")
        except ValueError:
            return None
    bas = tarih(m.group(1), m.group(2)) or tarih(m.group(1), m.group(4))
    bit = tarih(m.group(3), m.group(4)) if m.group(3) else None
    return bas, bit


def tr_baslik(s):
    s = (s or "").strip().replace("I", "ı").replace("İ", "i").lower()
    return " ".join(k[:1].replace("i", "İ").replace("ı", "I").upper() + k[1:] for k in s.split())


def bim_urunleri(html):
    """Aktuel sayfasindaki urun kartlari: marka (subTitle), ad (title), miktar (gramajadet), fiyat."""
    sonuc = []
    for blok in re.split(r'<div class="product\b', html)[1:]:
        ad = re.search(r'<h2 class="title">\s*([^<]+?)\s*</h2>', blok)
        tam = re.search(r'class="text quantify">\s*([\d.]+),?\s*</div>\s*<div class="kusurArea">\s*<span class="number">\s*(\d+)', blok)
        if not ad or not tam:
            continue
        marka = re.search(r'<h2 class="subTitle">\s*([^<]*?)\s*</h2>', blok)
        mik = re.search(r'class="gramajadet">\s*•?\s*([^<]*?)\s*</div>', blok)
        adres = re.search(r'href="(/aktuel-urunler/[^"]+)"', blok)
        fiyat = float(tam.group(1).replace(".", "") + "." + tam.group(2))
        if fiyat <= 0:
            continue
        sonuc.append({"marka": tr_baslik(htmlmod.unescape(marka.group(1))) if marka else "",
                      "urun": tr_baslik(htmlmod.unescape(ad.group(1))),
                      "miktar": htmlmod.unescape(mik.group(1)).strip() if mik else "", "fiyat": fiyat,
                      "url": "https://www.bim.com.tr" + adres.group(1) if adres else BIM_AKTUEL})
        aktif.marka_duzelt(sonuc[-1])
    return sonuc


def bim_aktuel(urunler, cikti, durum, simdi, zaman):
    d = durum.setdefault("bim.com.tr", {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []})
    try:
        ana = istek(BIM_AKTUEL, json_mu=False, bekle_hatada=10, deneme=2)
    except Exception as e:
        d["hata"] += 1
        d["hatalar"].append(f"aktuel sayfasi: {e}"[:200])
        return
    sekmeler = {}
    for anahtar, etiket in re.findall(r'aktuel-urunler\.aspx\?Bim_AktuelTarihKey=(\d+)">\s*<span class="text">([^<]+)</span>', ana, re.I):
        sekmeler.setdefault(anahtar, etiket.strip())
    onb = {}
    for i, (anahtar, etiket) in enumerate(sekmeler.items()):
        if i:
            time.sleep(SITE_BEKLE)
        try:
            html = istek(f"{BIM_AKTUEL}?Bim_AktuelTarihKey={anahtar}", json_mu=False, bekle_hatada=10, deneme=2)
        except Exception as e:
            d["hata"] += 1
            d["hatalar"].append(f"{etiket}: {e}"[:200])
            continue
        liste = bim_urunleri(html)
        bas, bit = bim_tarihleri(etiket, simdi)
        onb[anahtar] = {"kod": "b", "magaza": "BİM", "baslik": f"Aktüel {etiket}", "bas": bas, "bit": bit,
                        "sayfa": f"{BIM_AKTUEL}?Bim_AktuelTarihKey={anahtar}", "pdf": None,
                        "urunler": [{k: o[k] for k in ("marka", "urun", "miktar", "fiyat", "url") if o.get(k) not in (None, "")} for o in liste]}
        print(f"BİM aktüel {etiket}: {len(liste)} ürün", flush=True)

    def normal(uid, kod):
        for kay in list(cikti["sehirler"].values()):
            v = (kay.get(uid) or {}).get(kod)
            if v and not v.get("farkli_boyut"):
                return v.get("fiyat")
        return None

    def olcek(u, p, fiyat):
        bizim = miktar(u.get("boyut", ""))
        if p[1] and p[2] and bizim and p[2][1]:
            return fiyat * bizim[1] / p[2][1]
        return None

    bugun = simdi.strftime("%Y-%m-%d")
    yeni = katalog.katalog_firsatlari(onb, urunler, puanla, olcek, bugun, zaman, normal, kaynak="bim.com.tr",
                                      etiket="BİM aktüel", dogrulama="bim.com.tr aktüel ürünler sayfasından okundu",
                                      yaklasan=cikti.setdefault("yaklasan", []))
    for f in yeni:
        f["tur"] = "katalog"  # magazada gecerli fiyat (stoklarla sinirli)
        if not f.get("bitis"):
            f["kosul"] += ", stoklarla sınırlı"
    cikti["firsatlar"] += yeni
    d["basarili"] += len({f["urun"] for f in yeni})
    cikti["kataloglar_bim"] = [{k: v.get(k) for k in ("magaza", "kod", "baslik", "bas", "bit", "sayfa")} |
                               {"urun_sayisi": len(v["urunler"])} for v in onb.values()]
    # Uygulamadaki "Kataloglar" sekmesi icin tum aktuel urunler (yalniz takip edilenler degil)
    cikti["bim_aktuel"] = [{k: v.get(k) for k in ("magaza", "kod", "baslik", "bas", "bit", "sayfa", "urunler")} for v in onb.values()]
    print(f"BİM aktüel: {len(onb)} dönem, {sum(len(v['urunler']) for v in onb.values())} ürün, "
          f"{len(yeni)} takip edilen ürünle eşleşti", flush=True)


# ---------------- duydum.com katalog fiyat listeleri ----------------
# duydum.com yerel marketlerin (Duzpas, Halkmar vb.) brosurlerini urun urun yapisal veri (schema.org
# OfferCatalog) olarak yayimliyor; robots.txt izinli. Yapay zeka gerekmez: urun adi + fiyat + gecerlilik.
DUYDUM = "https://duydum.com"


def duydum_katalog(html):
    for blok in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', html, re.S):
        if "OfferCatalog" not in blok:
            continue
        try:
            v = json.loads(blok)
        except ValueError:
            continue
        if isinstance(v, dict) and v.get("@type") == "OfferCatalog":
            return v
    return None


def duydum_topla(urunler, cikti, durum, simdi, zaman):
    d = durum.setdefault("duydum.com", {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []})
    bugun = simdi.strftime("%Y-%m-%d")
    onb = {}
    for sehir in oku(os.path.join(KOK, "sehirler.json"), {}).get("sehirler", []):
        slug = sehir.get("duydum")
        if not slug:
            continue
        try:
            ana = istek(f"{DUYDUM}/{slug}", json_mu=False, bekle_hatada=10, deneme=2)
        except Exception as e:
            d["hata"] += 1
            d["hatalar"].append(f"{slug}: {e}"[:200])
            continue
        kataloglar = re.findall(r'href="(https://duydum\.com/[a-z0-9-]+/katalog/[a-z0-9-]+)"', ana)
        # Sehre ozel (yerel) marketlerin sayfalari: en yeni 3 katalogu
        yerel = re.findall(r'href="(https://duydum\.com/[a-z0-9-]*' + re.escape(slug) + r'-aktuel-katalogu-indirimleri)"', ana)
        yerel += [f"{DUYDUM}/{m}-aktuel-katalogu-indirimleri" for m in sehir.get("duydum_marketler", [])]
        for m in dict.fromkeys(yerel):
            time.sleep(SITE_BEKLE)
            try:
                mh = istek(m, json_mu=False, bekle_hatada=10, deneme=1)
                kataloglar += re.findall(r'href="(https://duydum\.com/[a-z0-9-]+/katalog/[a-z0-9-]+)"', mh)[:3]
            except Exception as e:
                d["hatalar"].append(f"{m}: {e}"[:200])
        for adres in list(dict.fromkeys(kataloglar))[:20]:
            time.sleep(SITE_BEKLE)
            try:
                k = duydum_katalog(istek(adres, json_mu=False, bekle_hatada=10, deneme=1))
            except Exception as e:
                d["hata"] += 1
                d["hatalar"].append(f"{adres}: {e}"[:200])
                continue
            if not k:
                continue
            teklifler = [o for o in k.get("itemListElement") or [] if isinstance(o, dict) and o.get("price")]
            if not teklifler:
                continue
            bit = max((o.get("priceValidUntil") or "") for o in teklifler) or None
            if bit and bit < bugun:
                continue
            satici = ((teklifler[0].get("seller") or {}).get("name")) or k.get("name", "").split(" Kataloğu")[0]
            kod = market_kodu(satici)
            bas, _ = bim_tarihleri(k.get("name", "").split("—")[-1], simdi)
            onb[adres] = {"kod": kod, "magaza": satici, "baslik": k.get("name", ""), "bas": bas, "bit": bit,
                          "sayfa": adres, "pdf": None, "sehir": sehir["ad"],
                          "urunler": [{"marka": "", "urun": str(o.get("name", "")), "miktar": "", "fiyat": float(o["price"])}
                                      for o in teklifler]}
            print(f"duydum {satici} ({sehir['ad']}): {k.get('name')} -> {len(teklifler)} ürün", flush=True)

    def normal(uid, kod):
        for kay in [cikti["sehirler"].get(v["sehir"]) or {} for v in onb.values()][:1] + [cikti["site"], cikti["online"]]:
            v = (kay.get(uid) or {}).get(kod)
            if v and not v.get("farkli_boyut"):
                return v.get("fiyat")
        return None

    def olcek(u, p, fiyat):
        bizim = miktar(u.get("boyut", ""))
        if p[1] and p[2] and bizim and p[2][1]:
            return fiyat * bizim[1] / p[2][1]
        return None

    sehir_of = {v["sayfa"]: v["sehir"] for v in onb.values()}
    yeni = katalog.katalog_firsatlari(onb, urunler, puanla, olcek, bugun, zaman, normal, kaynak="duydum.com",
                                      etiket="Broşür fiyatı",
                                      dogrulama="duydum.com katalog listesinden okundu, broşürden kontrol et")
    for f in yeni:
        f["sehir"] = sehir_of.get(f["url"])
    cikti["firsatlar"] += yeni
    d["basarili"] += len({f["urun"] for f in yeni})
    if onb and not yeni:  # kataloglar okundu ama takip edilen urun yok: saglik ekraninda "bakilmadi" gorunmesin
        d["bulunamadi"] += len(urunler)
    cikti["kataloglar_duydum"] = [{k: v.get(k) for k in ("magaza", "kod", "baslik", "bas", "bit", "sayfa", "sehir")} |
                                  {"urun_sayisi": len(v["urunler"])} for v in onb.values()]
    print(f"duydum: {len(onb)} geçerli katalog, {len(yeni)} takip edilen ürünle eşleşti", flush=True)


# ---------------- Tarim Kredi kampanya sayfasi + akakce brosurleri ----------------
# Ikisi de urun adini ve fiyati yazi olarak yayimliyor (robots.txt izinli); Gemini gerekmez. akakce, sitesi okunamayan
# marketler icin (sehirler.json "akakce_brosur"); baska kaynaktan da gelen urunun akakce kopyasi atilir. Sonuc {kaynak: [katalog]} olarak doner ve
# veri/katalog-aktif.json'a yazilir; None = bu tur okunamadi, onceki kayitlar korunur.
AK_BROSUR_BEKLE = float(os.environ.get("AK_BROSUR_BEKLE", "15"))
AK_BROSUR_EN_COK = int(os.environ.get("AK_BROSUR_EN_COK", "15"))  # bir turda acilacak en cok brosur sayfasi
AK_LISTE_SAAT = 10  # marketin brosur listesi bu kadar saatte bir acilir (gunde cok tur olsa da)
AK_EN_UZUN_GUN = 45  # daha uzun sureli "brosurler" tarihi belirsiz sosyal medya paylasimlari: okunmaz
AK_BROSUR_YENILE = 2  # gun: brosure sonradan urun eklenebildigi icin bu kadar gunde bir yeniden okunur


def tkkoop_kataloglari(sozluk, onceki_kataloglar, simdi, zaman, d):
    ana = istek(bs.TKKOOP, json_mu=False, bekle_hatada=10, deneme=2)
    # Adreste ondalik ayraci kaybolan miktarlar urun sayfasindan bir kez okunur, sonraki turlarda onceki kayittan gelir
    bilinen = {o["url"]: o.get("miktar") for k in onceki_kataloglar if k.get("kaynak") == "tkkoop.com.tr"
               for o in k.get("urunler", []) if o.get("url") and o.get("miktar")}
    liste = []
    for adres in bs.tkkoop_kampanyalar(ana):
        time.sleep(SITE_BEKLE)
        html = istek(adres, json_mu=False, bekle_hatada=10, deneme=2)
        baslik = bs.tkkoop_baslik(html)
        bas, bit = bim_tarihleri(baslik, simdi)
        urunler = bs.tkkoop_urunleri(html, sozluk, tr_baslik)
        for o in urunler:
            if o.pop("miktar_kesin"):
                continue
            o["miktar"] = bilinen.get(o["url"], "")
            if not o["miktar"]:
                time.sleep(SITE_BEKLE)
                try:
                    o["miktar"] = bs.tkkoop_sayfa_miktari(istek(o["url"], json_mu=False, bekle_hatada=5, deneme=1))
                except Exception as e:
                    d["hatalar"].append(f"{o['url']}: {e}"[:200])
        print(f"Tarım Kredi {baslik}: {len(urunler)} ürün ({bas} - {bit})", flush=True)
        if urunler:
            liste.append({"id": "tkkoop:" + adres.rsplit("/", 1)[-1] + ":" + (bas or ""), "kod": "t", "magaza": "Tarım Kredi Koop",
                          "baslik": baslik, "bas": bas, "bit": bit, "sayfa": adres, "pdf": None, "okundu": zaman, "urunler": urunler})
    if not liste:
        raise RuntimeError("kampanya sayfasında fiyatlı ürün bulunamadı (sayfa yapısı değişmiş olabilir)")
    return liste


def akakce_brosurleri(sozluk, sehirler, onceki_kataloglar, simdi, zaman, d):
    onceki = {}
    for k in onceki_kataloglar:
        if k.get("kaynak") == "akakce.com":
            onceki.setdefault(k["id"].split(":")[1], k)
    bugun, sinir = simdi.strftime("%Y-%m-%d"), (simdi - timedelta(days=AK_BROSUR_YENILE)).strftime("%Y-%m-%dT%H:%M")
    liste_sinir = (simdi - timedelta(hours=AK_LISTE_SAAT)).strftime("%Y-%m-%dT%H:%M")
    # Okunan sayfalarin ham kaydi: katalog-aktif.json'da baska kaynakla ayni urunler atildigi icin oradan geri alinamaz
    onb_yolu = os.path.join(KOK, "veri", "akakce-brosur.json")
    onb = oku(onb_yolu, {})
    listeler, okunan = onb.get("listeler", {}), onb.get("brosurler", {})
    hedef = {}  # market -> sehirler (ayni market iki sehirde istense de bir kez okunur)
    for sehir in sehirler:
        for m in sehir.get("akakce_brosur", []):
            hedef.setdefault(m, []).append(sehir["ad"])
    liste, acilan, engel = [], 0, False

    def ekle(kayit, bid, market):
        for ad in hedef[market]:
            liste.append(dict(kayit, id=f"akakce:{bid}:{ad}", sehir=ad))

    def oku_sayfa(adres):
        time.sleep(AK_BROSUR_BEKLE)
        return istek(adres, json_mu=False, bekle_hatada=30, deneme=1)

    for market in hedef:
        kod, magaza = bs.AKAKCE_MARKET[market]
        eskiler = {b: k for b, k in onceki.items() if k.get("kod") == kod}
        eskiler.update({b: k for b, k in okunan.items() if k.get("kod") == kod})
        brosurler = None
        if (listeler.get(market) or {}).get("zaman", "") > liste_sinir:
            brosurler = listeler[market]["brosurler"]
        elif not engel:
            try:
                brosurler = bs.akakce_listesi(oku_sayfa(f"{bs.AKAKCE}/brosurler/{market}"), market)
                listeler[market] = {"zaman": zaman, "brosurler": brosurler}
            except Exception as e:
                engel = "403" in str(e) or "429" in str(e)
                d["hata"] += 1
                d["hatalar"].append(f"{market}: {e}"[:200])
        if brosurler is None:  # liste okunamadi: bu marketin onceki brosurleri kalsin
            for bid, k in eskiler.items():
                ekle(k, bid, market)
            continue
        for b in brosurler:
            if (b["bit"] and b["bit"] < bugun) or b["baslik"].startswith("5M"):  # 5M Migros yalniz buyuk magazalar
                continue
            if b["bas"] and b["bit"] and (datetime.strptime(b["bit"], "%Y-%m-%d") - datetime.strptime(b["bas"], "%Y-%m-%d")).days > AK_EN_UZUN_GUN:
                continue
            eski, urunler, okundu = eskiler.get(b["id"]), None, zaman
            if eski and (eski.get("okundu") or "") > sinir:
                urunler, okundu = eski["urunler"], eski["okundu"]
            elif not engel and acilan < AK_BROSUR_EN_COK:
                acilan += 1
                try:
                    urunler = bs.akakce_urunleri(oku_sayfa(b["sayfa"]), sozluk)
                    if urunler is None:
                        raise RuntimeError("broşür verisi bulunamadı (sayfa yapısı değişmiş olabilir)")
                    print(f"akakçe {magaza} {b['baslik']} ({b['bas']} - {b['bit']}): {len(urunler)} ürün", flush=True)
                except Exception as e:
                    engel = "403" in str(e) or "429" in str(e)
                    d["hata"] += 1
                    d["hatalar"].append(f"{b['id']}: {e}"[:200])
            if urunler is None and eski:
                urunler, okundu = eski["urunler"], eski.get("okundu")
            if urunler is None:
                continue
            kayit = {"kod": kod, "magaza": magaza, "baslik": b["baslik"], "bas": b["bas"], "bit": b["bit"],
                     "sayfa": b["sayfa"], "pdf": None, "okundu": okundu, "urunler": urunler}
            okunan[b["id"]] = kayit  # bos olan da saklanir: her turda yeniden acilmasin
            if urunler:
                ekle(kayit, b["id"], market)
    if engel:
        print("akakçe engeli/hız sınırı: kalan broşürler sonraki tura bırakıldı", flush=True)
    yaz(onb_yolu, {"listeler": {m: v for m, v in listeler.items() if m in hedef},
                   "brosurler": {b: k for b, k in okunan.items() if not k.get("bit") or k["bit"] >= bugun}})
    return liste


def akakce_kopyalarini_at(firsatlar):
    """Ayni market ve urunun ayni fiyatli firsati baska kaynaktan (okatalog, Instagram...) da geldiyse ya da birden cok
    akakce brosurunde varsa akakce kopyasi yazilmaz. "resim" alani olanlar akakce urun sayfasindandir, onlara dokunulmaz."""
    def anahtar(f):
        return f["urun"], f["market"], round(f.get("firsat_fiyati") or 0, 2)

    def brosur(f):
        return f.get("kaynak") == "akakce.com" and "resim" not in f and str(f.get("url") or "").startswith(bs.AKAKCE + "/brosurler/")
    gorulen = {anahtar(f) for f in firsatlar if not brosur(f)}
    sonuc = []
    for f in firsatlar:
        if brosur(f):
            if anahtar(f) in gorulen:
                continue
            gorulen.add(anahtar(f))
        sonuc.append(f)
    return sonuc


def brosur_siteleri_topla(urunler, cikti, durum, sehirler, simdi, zaman):
    onceki = oku(os.path.join(KOK, "veri", "katalog-aktif.json"), {}).get("kataloglar", [])
    markalar = [u.get("marka") for u in urunler]
    for s in oku(os.path.join(KOK, "veri", "katalog.json"), {}).values():
        markalar += [o.get("marka") for v in s.values() for o in v.get("urunler") or []]
    sozluk = bs.marka_sozlugu(filter(None, markalar))
    ekler, bugun = {}, simdi.strftime("%Y-%m-%d")

    def olcek(u, p, fiyat):
        bizim = miktar(u.get("boyut", ""))
        if p[1] and p[2] and bizim and p[2][1]:
            return fiyat * bizim[1] / p[2][1]
        return None

    kaynaklar = [
        ("tkkoop.com.tr", "TKKOOP", lambda d: tkkoop_kataloglari(sozluk, onceki, simdi, zaman, d),
         "Tarım Kredi kampanyası", "tkkoop.com.tr kampanya sayfasından okundu"),
        ("akakce.com", "AKAKCE_BROSUR", lambda d: akakce_brosurleri(sozluk, sehirler, onceki, simdi, zaman, d),
         "Broşür fiyatı", "akakçe broşür kaydından okundu; kart ya da adet koşulu olabilir, broşürden kontrol et")]
    for kaynak, anahtar, topla_fn, etiket, dogrulama in kaynaklar:
        ekler[kaynak] = None
        if os.environ.get(anahtar, "1") != "1":
            continue
        d = durum["akakce_brosur" if kaynak == "akakce.com" else kaynak] = {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}
        try:
            liste = ekler[kaynak] = topla_fn(d)
        except Exception as e:
            d["hata"] += 1
            d["hatalar"].append(str(e)[:200])
            print(f"{kaynak} okunamadi: {e}"[:200], flush=True)
            liste = [k for k in onceki if k.get("kaynak") == kaynak]
        eslesen = 0
        liste = [{"pdf": None, **k} for k in liste]  # onceki dosyadan gelen kayitlarda bos alanlar yazili degil
        for sehir in {k.get("sehir") for k in liste}:
            def normal(uid, kod, ad=sehir or "Düzce"):
                for kay in ((cikti["sehirler"].get(ad) or {}).get(uid), cikti["site"].get(uid), cikti["online"].get(uid)):
                    if kay and kod in kay and not kay[kod].get("farkli_boyut"):
                        return kay[kod].get("fiyat")
                return None

            gelecek = []
            yeni = katalog.katalog_firsatlari({k["id"]: k for k in liste if k.get("sehir") == sehir}, urunler, puanla, olcek, bugun,
                                              zaman, normal, kaynak=kaynak, etiket=etiket, dogrulama=dogrulama, yaklasan=gelecek)
            for f in yeni + gelecek:
                f["sehir"] = sehir
            cikti["firsatlar"] += yeni
            cikti.setdefault("yaklasan", []).extend(gelecek)
            eslesen += len(yeni)
        d["basarili"] += len({f["urun"] for f in cikti["firsatlar"] if f["kaynak"] == kaynak})
        print(f"{kaynak}: {len(liste)} katalog, {sum(len(k['urunler']) for k in liste)} ürün, {eslesen} takip edilen ürünle eşleşti", flush=True)
    return ekler


# ---------------- ana akis ----------------

def kismi_birlestir(onceki, yeni, idler):
    """Yalniz 'idler' urunleri toplanan kisa turu onceki tam veriyle birlestirir. Bu urunlerde yeni
    olcumler eskilerin ustune yazilir (bu turda bakilmayan kaynaklarin kayitlari korunur)."""
    if not onceki.get("sehirler"):
        return yeni
    s = json.loads(json.dumps(onceki))

    def tablo(eski_t, yeni_t):
        for uid in idler:
            if uid in yeni_t:
                birles = dict(eski_t.get(uid) or {})
                birles.update(yeni_t[uid])
                eski_t[uid] = birles
    for ad, t in yeni.get("sehirler", {}).items():
        tablo(s.setdefault("sehirler", {}).setdefault(ad, {}), t)
    for bol in ("site", "online"):
        tablo(s.setdefault(bol, {}), yeni.get(bol, {}))
    for bol in ("cesitler", "benzerler", "eslesmeler", "baglantilar"):
        for uid in idler:
            if uid in (yeni.get(bol) or {}):
                s.setdefault(bol, {})[uid] = yeni[bol][uid]
    for uid in idler:
        if uid in (yeni.get("bulunamadi") or {}):
            s.setdefault("bulunamadi", {})[uid] = yeni["bulunamadi"][uid]
        elif uid in (s.get("bulunamadi") or {}) and any(uid in t for t in [yeni.get("site", {}), yeni.get("online", {})] + list(yeni.get("sehirler", {}).values())):
            del s["bulunamadi"][uid]
    # Site firsatlari yenilenir; brosur/Instagram/akakce firsatlari (bu turda bakilmadi) korunur
    korunan = ("okatalog.com", "zirhlitoptanmarket.com", "instagram.com", "akakce.com")
    s["firsatlar"] = [f for f in s.get("firsatlar", []) if f.get("urun") not in idler or f.get("kaynak") in korunan] + \
                     [f for f in yeni.get("firsatlar", []) if f.get("kaynak") not in korunan]
    s["inceleme"] = [x for x in s.get("inceleme", []) if x.get("urun") not in idler] + yeni.get("inceleme", [])
    s["guncelleme"] = yeni["guncelleme"]
    s["dilim"] = yeni.get("dilim")
    s["kismi_guncelleme"] = {"zaman": yeni["guncelleme"], "urunler": sorted(idler), "durum": yeni.get("durum")}
    hepsi = set(s.get("eslesmeler", {})) | {u for t in s.get("sehirler", {}).values() for u in t} | set(s.get("site", {})) | set(s.get("online", {}))
    var = {u for t in s.get("sehirler", {}).values() for u in t} | set(s.get("site", {})) | set(s.get("online", {}))
    s["kapsama"] = {"toplam": (onceki.get("kapsama") or {}).get("toplam", len(hepsi)), "gercek_fiyatli": len(var)}
    return s

def oku(yol, varsayilan):
    try:
        with open(yol, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return varsayilan


def yaz(yol, veri):
    os.makedirs(os.path.dirname(yol), exist_ok=True)
    gecici = yol + ".tmp"
    with open(gecici, "w", encoding="utf-8") as f:
        json.dump(veri, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(gecici, yol)


BASLANGIC = time.time()


def saglik_guncelle(onceki, durum, zaman):
    """Kaynak basina son basarili / son basarisiz tarama zamanini turlar arasinda tasir (uygulamadaki saglik ekrani icin)."""
    s = {k: dict(v) for k, v in onceki.items() if isinstance(v, dict)}
    for ad, d in durum.items():
        k = s.setdefault(ad, {})
        k["son_tur"] = zaman
        k["bulunan"] = d.get("basarili", 0)
        if d.get("basarili", 0) > 0:
            k["son_basarili"] = zaman
            k["ardisik_basarisiz"] = 0
        sorun = d.get("hata", 0) > 0 or (d.get("basarili", 0) == 0 and d.get("hatalar"))
        if sorun:
            k["son_basarisiz"] = zaman
            k["hata_nedeni"] = (d.get("hatalar") or ["bilinmeyen hata"])[0][:200]
        if d.get("basarili", 0) == 0:
            k["ardisik_basarisiz"] = k.get("ardisik_basarisiz", 0) + 1
    return s


def main():
    urunler = oku(os.path.join(KOK, "urunler.json"), {}).get("urunler", [])
    bilinen = {u["id"] for u in urunler}
    for u in oku(os.path.join(KOK, "urunler-kullanici.json"), {}).get("urunler", []):
        if isinstance(u, dict) and u.get("id") and u.get("ad") and u["id"] not in bilinen:
            u.setdefault("marka", u["ad"].split()[0])
            urunler.append(kullanici_urunu(u))
            bilinen.add(u["id"])
    sehirler = oku(os.path.join(KOK, "sehirler.json"), {}).get("sehirler", [])
    fiyat_yolu = os.path.join(KOK, "veri", "fiyatlar.json")
    gecmis_yolu = os.path.join(KOK, "veri", "gecmis.json")
    onceki = oku(fiyat_yolu, {})
    gecmis = sifirlari_at(oku(gecmis_yolu, {}))
    simdi = datetime.now(TR)
    zaman = simdi.strftime("%Y-%m-%dT%H:%M")
    # Kullanici kurali (13 Ara): gramaj/hacim birebir aranmaz; her boyut toplanir, fiyat bizim boyuta
    # olceklenir (paket_fiyati + farkli_boyut korunur), karsilastirma birim fiyatla yapilir.
    if os.environ.get("BOYUT_SERBEST", "1") == "1":
        for u in urunler:
            u["boyut_kesin"] = False
    yalniz = set(filter(None, os.environ.get("YALNIZ_URUN", "").split(",")))
    # Uygulamadan "simdi guncelle" (yalniz sepet urunleri): kisa tur, sonuc mevcut veriyle birlestirilir
    kismi = set(filter(None, os.environ.get("SEPET_URUN", "").split(","))) - {""}
    if kismi and not yalniz:
        urunler = [u for u in urunler if u["id"] in kismi]
        kismi = {u["id"] for u in urunler}
        for k in ("KATALOG", "SOSYAL", "AKAKCE_WATSONS", "AKAKCE_BROSUR"):
            os.environ.setdefault(k, "0")
        os.environ.setdefault("AKAKCE_ARAMA", "0")
        print(f"Kismi tur (uygulama istegi): {sorted(kismi)}", flush=True)
    if yalniz:
        urunler = [u for u in urunler if u["id"] in yalniz]

    # Zamanli turda yalniz bir kaynak grubu okunur (GRUP); "simdi guncelle" kisa turu grup dinlemez
    siteler = {**MAGAZA_SITELERI, **kullanici_siteleri()}
    grup = "" if kismi else os.environ.get("GRUP", "").strip()
    secilen = gruplar.grup_sec(grup, siteler)
    mf_var, ak_var = gruplar.taranir("marketfiyati", secilen), gruplar.taranir("akakce", secilen)
    print(f"Grup {grup}: {', '.join(sorted(secilen))}" if secilen else "Grup yok: butun kaynaklar", flush=True)

    durum = {k: {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}
             for k, var in (("marketfiyati", mf_var), ("akakce", ak_var)) if var}
    cikti = {"guncelleme": zaman, "dilim": "sabah" if simdi.hour < 13 else "aksam",
             "sehirler": {}, "cesitler": {}, "benzerler": {}, "inceleme": [], "bulunamadi": {}, "firsatlar": [], "yaklasik": {}, "baglantilar": {}, "site": {}, "online": {}, "eslesmeler": {}, "durum": durum}

    gruplar.onceki_tasi(onceki, cikti, {u["id"] for u in urunler}, sehirler, siteler, secilen, simdi.strftime("%Y-%m-%d"))

    ardisik_hata = 0
    for sehir in sehirler if mf_var else []:
        ardisik_hata = 0
        ad = sehir["ad"]
        sehir_cikti = cikti["sehirler"].setdefault(ad, {})
        for u in urunler:
            if ardisik_hata >= 5:  # kaynak calismiyor: bosuna beklemeyelim
                r = None
                eski = (onceki.get("sehirler", {}).get(ad, {}) or {}).get(u["id"])
                if eski:
                    sehir_cikti[u["id"]] = {k: dict(v, eski=True, durum="erisilemedi") for k, v in eski.items()}
                continue
            try:
                r = mf_ara(u, sehir)
                ardisik_hata = 0
            except Exception as e:  # ag hatasi vb.
                ardisik_hata += 1
                print(f"HATA {ad}/{u['id']}: {e}"[:300], flush=True)
                durum["marketfiyati"]["hata"] += 1
                if len(durum["marketfiyati"]["hatalar"]) < 10:
                    durum["marketfiyati"]["hatalar"].append(f"{ad}/{u['id']}: {e}"[:200])
                eski = (onceki.get("sehirler", {}).get(ad, {}) or {}).get(u["id"])
                if eski:
                    sehir_cikti[u["id"]] = {k: dict(v, eski=True, durum="erisilemedi") for k, v in eski.items()}
                time.sleep(MF_BEKLE)
                continue
            if r and r["marketler"]:
                print(f"{ad}/{u['id']}: {r['eslesen']} -> {len(r['marketler'])} market, {len(r['cesitler'])} cesit", flush=True)
                durum["marketfiyati"]["basarili"] += 1
                sehir_cikti[u["id"]] = r["marketler"]
                if r["cesitler"]:
                    cikti["cesitler"].setdefault(ad, {})[u["id"]] = r["cesitler"]
                try:
                    time.sleep(MF_BEKLE)
                    kendi = {r["mf_id"]} | {c["mf_id"] for c in r["cesitler"]}
                    bz = mf_benzerler(u, sehir, kendi)
                    if bz:
                        cikti["benzerler"].setdefault(ad, {})[u["id"]] = bz
                except Exception as e:
                    print(f"benzer hatasi {ad}/{u['id']}: {e}"[:200], flush=True)
                cikti["eslesmeler"].setdefault(u["id"], {
                    "eslesen": r["eslesen"], "mf_id": r["mf_id"], "puan": r["puan"],
                    "guven": "kesin" if (u.get("mf_id") or u.get("barkod")) else ("yuksek" if r["puan"] >= 1.1 and not r["farkli_boyut"] else ("orta" if r["puan"] >= 0.8 else "dusuk")),
                    "eslesme_turu": "farkli_ambalaj" if r["farkli_boyut"] else "ayni_urun",
                    "miktar": r.get("miktar"), "barkod": u.get("barkod") or None,
                    "kullanici_urunu": bool(u.get("kullanici"))})
            else:
                durum["marketfiyati"]["bulunamadi"] += 1
                cikti["bulunamadi"].setdefault(u["id"], {})["marketfiyati"] = f"{ad}: uyan urun yok"
            time.sleep(MF_BEKLE)
        print(f"{ad}: {len(sehir_cikti)}/{len(urunler)} urun", flush=True)

    # akakce: adresi bilinmeyen urunler icin aramada bul (her calismada en cok AKAKCE_ARAMA tane), adresi sakla
    ak_yolu = os.path.join(KOK, "veri", "akakce-adresleri.json")
    ak_adres = oku(ak_yolu, {})
    # Eski aramalarda bulunan coklu paket/set sayfalarini ele (or. '3 x 85 ml', '500 ml x 2 adet'); yeniden aranir
    bilinen_u = {u["id"]: u for u in urunler}
    for uid, adres in list(ak_adres.items()):
        ad = (adres or "").rsplit("/", 1)[-1].replace("en-ucuz-", "").split(",")[0].replace("-fiyati", "").replace("-", " ")
        if adres and uid in bilinen_u and coklu_paket(ad, bilinen_u[uid]):
            print(f"akakce adres {uid} coklu paket, yeniden aranacak: {ad}", flush=True)
            del ak_adres[uid]
    aranacak = [u for u in urunler if not u.get("akakce") and not ak_adres.get(u["id"])][:int(os.environ.get("AKAKCE_ARAMA", "6")) if ak_var else 0]
    for u in aranacak:
        try:
            ak_adres[u["id"]] = akakce_bul(u)
            print(f"akakce adres {u['id']}: {ak_adres[u['id']] or 'bulunamadi'}", flush=True)
        except Exception as e:
            print(f"akakce arama hatasi {u['id']}: {e}"[:200], flush=True)
            break  # hiz siniri olabilir; bu calismada aramayi birak
        time.sleep(AK_BEKLE)
    for u in urunler:
        if not u.get("akakce") and ak_adres.get(u["id"]):
            u["akakce"] = ak_adres[u["id"]]
    ak_urunler = [u for u in urunler if u.get("akakce", "").startswith("https://www.akakce.com/")]
    # akakce sayfa ayristirmasi henuz dogrulanmadi (yanlis saticiya fiyat yazabiliyor): AKAKCE=1 olmadan fiyat alinmaz
    if os.environ.get("AKAKCE") != "1" or not ak_var:
        ak_urunler = []
    for i, u in enumerate(ak_urunler):
        if i:
            time.sleep(AK_BEKLE)
        try:
            html = istek(u["akakce"], json_mu=False, bekle_hatada=60, deneme=2)
            r = akakce_coz(html)
        except Exception as e:
            durum["akakce"]["hata"] += 1
            if len(durum["akakce"]["hatalar"]) < 10:
                durum["akakce"]["hatalar"].append(f"{u['id']}: {e}"[:200])
            eski = onceki.get("online", {}).get(u["id"])
            if eski:
                cikti["online"][u["id"]] = {k: dict(v, eski=True, durum="erisilemedi") for k, v in eski.items()}
            continue
        if r:
            durum["akakce"]["basarili"] += 1
            cikti["online"][u["id"]] = r
            print(f"akakce {u['id']}: " + ", ".join(f"{k} {v['fiyat']}" for k, v in r.items()), flush=True)
        else:
            durum["akakce"]["bulunamadi"] += 1

    if os.environ.get("MAGAZALAR", "1") == "1":
        magaza_topla(urunler, cikti, durum, onceki, ak_adres, zaman, secilen)
    if os.environ.get("BIM_AKTUEL", "1") == "1":
        bim_aktuel(urunler, cikti, durum, simdi, zaman)
    if os.environ.get("DUYDUM", "1") == "1":
        duydum_topla(urunler, cikti, durum, simdi, zaman)
    brosur_ekleri = brosur_siteleri_topla(urunler, cikti, durum, sehirler, simdi, zaman)

    # Watsons: sitesi otomatik istemcilere zaman zaman 403 veriyor (magaza_topla dener); okunamazsa fiyati akakce urun sayfasindaki "Piyasa fiyatlari"
    # listesinin yalniz Watsons satirindan alinir (sayfa adi bizim urunle birebir uymali). Ayni sayfadaki
    # "Indirim brosurlerinden fiyatlar" satirlari da brosur firsati olarak yazilir.
    if ak_var and os.environ.get("AKAKCE_WATSONS", "1") == "1":
        durum["akakce_watsons"] = {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}
        dw = durum["akakce_watsons"]
        ak_ilk = True
        for u in urunler:
            adres = u.get("akakce") or ak_adres.get(u["id"])
            if not (adres or "").startswith("https://www.akakce.com/"):
                continue
            if not ak_ilk:
                time.sleep(AK_BEKLE)
            ak_ilk = False
            try:
                html = istek(adres, json_mu=False, bekle_hatada=60, deneme=2)
            except Exception as e:
                dw["hata"] += 1
                dw["hatalar"].append(f"{u['id']}: {e}"[:200])
                eski = (onceki.get("online", {}).get(u["id"]) or {}).get("w")
                if eski:
                    cikti["online"].setdefault(u["id"], {})["w"] = dict(eski, eski=True, durum="erisilemedi")
                if "429" in str(e) or "403" in str(e):
                    print("akakce hiz siniri/engel: Watsons adimi birakildi", flush=True)
                    break
                continue
            r = akakce_sayfa(html, u)
            if r is None:
                dw["bulunamadi"] += 1
                dw["hatalar"].append(f"{u['id']}: akakce sayfasi urunle birebir uymuyor, adres yeniden aranacak")
                ak_adres.pop(u["id"], None)  # bir sonraki turda yeniden aranir
                continue
            w = next((f for ad, f in r["satici"].items() if market_kodu(ad) == "w"), None)
            kendi = cikti["online"].get(u["id"], {}).get("w") or {}
            if kendi.get("kaynak") == "watsons.com.tr" and not kendi.get("eski"):
                pass  # Watsons'in kendi sitesinden okundu; akakce satiri ustune yazilmaz
            elif w:
                dw["basarili"] += 1
                cikti["online"].setdefault(u["id"], {})["w"] = {
                    "fiyat": w, "kaynak": "akakce", "kaynak_adi": "akakçe (Watsons satıcı satırı)", "kanal": "online",
                    "satici": "Watsons", "url": adres, "baslik": r["baslik"], "zaman": zaman,
                    "piyasa_en_dusuk": r["en_dusuk"]}
                if r["en_dusuk"] and w > 2.5 * r["en_dusuk"]:
                    # akakce'deki Watsons satiri piyasanin cok ustunde: eski/yanlis olabilir, plana girmesin
                    cikti["online"][u["id"]]["w"]["supheli"] = True
                    cikti["inceleme"].append({"sehir": "online", "urun": u["id"], "market": "w", "yeni": w,
                                              "neden": f"piyasa en dusugu {r['en_dusuk']} TL'nin 2,5 katindan fazla"})
                print(f"akakce Watsons {u['id']}: {r['baslik']} -> {w} TL", flush=True)
            else:
                dw["bulunamadi"] += 1
                cikti["bulunamadi"].setdefault(u["id"], {})["w"] = "akakçe'de Watsons satıcısı yok"
            for b in r["brosur"]:
                kod = market_kodu(b["market"])
                if kod.startswith("x:"):
                    continue
                bit = kalan_gun(b["kalan"], simdi)
                n = (cikti["online"].get(u["id"], {}).get(kod) or cikti["site"].get(u["id"], {}).get(kod) or {}).get("fiyat")
                cikti["firsatlar"].append({
                    "urun": u["id"], "market": kod, "kaynak": "akakce.com", "url": adres, "resim": b["resim"],
                    "baslik": f"{r['baslik']} ({b['market']} broşürü)", "normal_fiyat": n if n and n > b["fiyat"] else None,
                    "firsat_fiyati": b["fiyat"], "indirim_yuzde": round((1 - b["fiyat"] / n) * 100) if n and n > b["fiyat"] else None,
                    "tur": "katalog", "kosul": f"Broşür fiyatı ({b['kalan']})", "toplandi": zaman,
                    "baslangic": None, "bitis": bit, "katalog": f"{b['market']} broşürü (akakçe)",
                    "dogrulama": "akakçe broşür kaydından okundu, broşür resminden kontrol et"})

    # Brosurler (okatalog.com): sehir sayfasindaki market kataloglari, yeni olanlar bir kez Gemini ile okunur
    katalog_yolu = os.path.join(KOK, "veri", "katalog.json")
    katalog_onb = oku(katalog_yolu, {})
    if os.environ.get("KATALOG", "1") == "1":
        durum["okatalog"] = {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}
        bugun = simdi.strftime("%Y-%m-%d")
        for sehir in sehirler:
            if not sehir.get("okatalog"):
                continue
            onb = katalog_onb.setdefault(sehir["ad"], {})
            if sehir.get("zirhli_kataloglar"):  # once marketin kendi sitesi: okatalog'daki ayni katalog tekrar okunmaz
                durum["zirhlitoptanmarket.com"] = {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}
                market_kataloglari.zirhli_guncelle(onb, bugun, durum["zirhlitoptanmarket.com"])
            katalog.katalog_guncelle(onb, sehir["okatalog"], bugun, durum["okatalog"])

            def normal(uid, kod, ad=sehir["ad"]):
                for kay in ((cikti["sehirler"].get(ad) or {}).get(uid), cikti["site"].get(uid), cikti["online"].get(uid)):
                    if kay and kod in kay and not kay[kod].get("farkli_boyut"):
                        return kay[kod].get("fiyat")
                return None

            def olcek(u, p, fiyat):
                bizim = miktar(u.get("boyut", ""))
                if p[1] and p[2] and bizim and p[2][1]:
                    return fiyat * bizim[1] / p[2][1]
                return None

            gelecek = []
            yeni = katalog.katalog_firsatlari(onb, urunler, puanla, olcek, bugun, zaman, normal, yaklasan=gelecek)
            for f in yeni + gelecek:
                f["sehir"] = sehir["ad"]
            cikti.setdefault("yaklasan", []).extend(gelecek)
            # Tarim Kredi kampanyasi kendi sitesinden okunduysa ayni urunun resimden okunan kopyasi yazilmaz
            tk_site = {f["urun"] for f in cikti["firsatlar"] if f["kaynak"] == "tkkoop.com.tr"}
            yeni = [f for f in yeni if not (f["market"] == "t" and f["urun"] in tk_site)]
            cikti["firsatlar"] += yeni
            cikti.setdefault("kataloglar", {})[sehir["ad"]] = [
                {k: v.get(k) for k in ("magaza", "kod", "baslik", "bas", "bit", "sayfa", "pdf", "okundu")} | {"urun_sayisi": len(v.get("urunler") or [])}
                for v in sorted(onb.values(), key=lambda v: (v.get("bit") or "", v.get("magaza") or ""))]
            print(f"okatalog {sehir['ad']}: {len(onb)} brosur saklandi, {len(yeni)} takip edilen urun brosurde", flush=True)

    # Instagram paylasimlari (resmi Meta API). Hesaplar sosyal.json'da; paylasim bir kez Gemini ile okunur.
    sosyal_yolu = os.path.join(KOK, "veri", "sosyal.json")
    sosyal_onb = oku(sosyal_yolu, {})
    if os.environ.get("SOSYAL", "1") == "1":
        durum["instagram"] = {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}
        hesaplar = oku(os.path.join(KOK, "sosyal.json"), {}).get("hesaplar", [])
        sosyal.sosyal_guncelle(sosyal_onb, hesaplar, simdi.strftime("%Y-%m-%d"), durum["instagram"])

        def normal_genel(uid, kod):
            for kay in ((cikti["sehirler"].get("Düzce") or {}).get(uid), cikti["site"].get(uid), cikti["online"].get(uid)):
                if kay and kod in kay and not kay[kod].get("farkli_boyut"):
                    return kay[kod].get("fiyat")
            return None

        def olcek2(u, p, fiyat):
            bizim = miktar(u.get("boyut", ""))
            if p[1] and p[2] and bizim and p[2][1]:
                return fiyat * bizim[1] / p[2][1]
            return None

        yeni = katalog.katalog_firsatlari(sosyal_onb, urunler, puanla, olcek2, simdi.strftime("%Y-%m-%d"), zaman, normal_genel,
                                          kaynak="instagram.com", etiket="Instagram paylaşımı",
                                          dogrulama="Instagram paylaşım resminden yapay zekâ ile okundu, paylaşımdan kontrol et",
                                          yaklasan=cikti.setdefault("yaklasan", []))
        cikti["firsatlar"] += yeni
        print(f"Instagram: {len(sosyal_onb)} paylasim saklandi, {len(yeni)} takip edilen urun paylasimlarda", flush=True)

    cikti["firsatlar"] = akakce_kopyalarini_at(cikti["firsatlar"])
    cikti["yaklasan"] = akakce_kopyalarini_at(cikti.get("yaklasan", []))

    # Yaklasik fiyat: hicbir kaynakta gercek fiyati bulunamayan urunler icin akakce urun sayfasindaki
    # en dusuk-en yuksek piyasa fiyati (yapisal veri). Satici/sube belli degil; "yaklasik" diye ayri tutulur.
    for u in urunler:
        if any(u["id"] in t for t in cikti["sehirler"].values()) or u["id"] in cikti["online"] or u["id"] in cikti["site"]:
            cikti["yaklasik"].get("genel", {}).pop(u["id"], None)  # onceki turdan tasindi, artik gercek fiyati var
            continue
        if not ak_var:
            continue
        adres = u.get("akakce") or ak_adres.get(u["id"])
        if not adres:
            continue
        try:
            html = istek(adres, json_mu=False, bekle_hatada=30, deneme=1)
            for blok in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', html, re.S):
                try:
                    v = json.loads(blok)
                except ValueError:
                    continue
                for o in (v if isinstance(v, list) else [v]):
                    t = (o or {}).get("offers") or {}
                    alt, ust = t.get("lowPrice") or t.get("price"), t.get("highPrice")
                    if alt:
                        cikti["yaklasik"].setdefault("genel", {})[u["id"]] = {
                            "min": float(alt), "max": float(ust) if ust else None, "medyan": None, "para": "TRY",
                            "kaynak": "akakce.com", "toplandi": zaman, "sorgu": adres, "url": adres,
                            "baslik": o.get("name"), "satici_sayisi": t.get("offerCount"), "teklifler": [],
                            "not": "Yaklaşık piyasa fiyatı; satıcı ve stok doğrulanmadı"}
                        print(f"yaklasik {u['id']}: {alt}-{ust} ({o.get('name')})", flush=True)
                        break
                if u["id"] in cikti["yaklasik"].get("genel", {}):
                    break
        except Exception as e:
            print(f"yaklasik hatasi {u['id']}: {e}"[:200], flush=True)
        time.sleep(AK_BEKLE)

    # Her urun icin teyit baglantilari: Google Alisveris aramasi (kullanici tarayicida acar; otomatik okunmaz)
    for u in urunler:
        q = urllib.parse.quote_plus(" ".join(x for x in [u.get("marka"), u.get("ad"), u.get("boyut")] if x))
        cikti["baglantilar"][u["id"]] = {"google_alisveris": f"https://www.google.com/search?tbm=shop&q={q}",
                                        "akakce": u.get("akakce") or ak_adres.get(u["id"]) or None}
    # Market Fiyati kayitlarinda urun adresi yok: marketin sitesinde o urunu arayan baglanti eklenir
    for ad, tablo in cikti["sehirler"].items():
        for uid, mk in tablo.items():
            baslik = (cikti["eslesmeler"].get(uid) or {}).get("eslesen") or uid
            for kod, v in mk.items():
                if not v.get("url"):
                    alan = MARKET_ALANI.get(kod)
                    q = urllib.parse.quote_plus((f"site:{alan} " if alan else "") + baslik)
                    v["url"] = f"https://www.google.com/search?q={q}"
                    v["url_tur"] = "arama"

    # Kapsama: her urun icin gercek fiyat var mi, yoksa neden yok
    for u in urunler:
        var = any(u["id"] in t for t in cikti["sehirler"].values()) or u["id"] in cikti["online"] or u["id"] in cikti["site"]
        if not var:
            cikti["bulunamadi"].setdefault(u["id"], {}).setdefault(
                "marketfiyati", "Market Fiyati'nda uyan urun yok" if mf_var else "henuz bakilmadi, sirasi gelen turda taranacak")
    cikti["kapsama"] = {"toplam": len(urunler),
                        "gercek_fiyatli": sum(1 for u in urunler if any(u["id"] in t for t in cikti["sehirler"].values())
                                              or u["id"] in cikti["online"] or u["id"] in cikti["site"])}
    print("Kapsama:", cikti["kapsama"], flush=True)

    # Onceki olcumu ekle (uygulamadaki yukari/asagi oklar icin) ve gecmisi guncelle.
    urun_sozluk = {u["id"]: u for u in urunler}

    def isle(anahtar, tablo, onceki_tablo):
        for uid, mk in tablo.items():
            for kod, v in mk.items():
                if v.pop("_tasindi", None):
                    continue  # bu turun grubunda degil: onceki kayit, kendi toplanma zamaniyla aynen kalir
                o = (onceki_tablo.get(uid) or {}).get(kod)
                if v.get("eski"):
                    # Erisilemedi: son bilinen fiyat, ilk gozlem zamaniyla birlikte korunur
                    v.setdefault("toplandi", (o or {}).get("toplandi"))
                    continue
                v["toplandi"] = zaman
                v["sehir"] = anahtar
                # Karsilastirma birim fiyata gore (kullanici kurali): fiyat bizim boyuta olceklidir
                bm = miktar((urun_sozluk.get(uid) or {}).get("boyut", ""))
                if bm and isinstance(v.get("fiyat"), (int, float)):
                    v["birim_fiyat"] = birim_tl(v["fiyat"], bm)
                    v["birim"] = BIRIM_ADI.get(bm[0], bm[0])
                if o and isinstance(o.get("fiyat"), (int, float)) and o["fiyat"] > 0:
                    v["onceki"] = o["fiyat"]
                    if abs(v["fiyat"] - o["fiyat"]) / o["fiyat"] > ANORMAL_ORAN:
                        v["anormal"] = True
                        cikti["inceleme"].append({"sehir": anahtar, "urun": uid, "market": kod,
                                                  "onceki": o["fiyat"], "yeni": v["fiyat"]})
                seri = gecmis.setdefault(anahtar, {}).setdefault(uid, {}).setdefault(kod, [])
                if not seri or seri[-1][0] != zaman:
                    seri.append([zaman, v["fiyat"]])
                gecmis_kirp(seri, simdi)

    for ad, tablo in cikti["sehirler"].items():
        isle(ad, tablo, onceki.get("sehirler", {}).get(ad, {}))
    isle("online", cikti["online"], onceki.get("online", {}))
    isle("site", cikti["site"], onceki.get("site", {}))

    toplam = sum(durum[k]["basarili"] for k in durum)
    print(json.dumps(durum, ensure_ascii=False, indent=1))
    cikti["saglik"] = saglik_guncelle(onceki.get("saglik") or {}, durum, zaman)
    cikti["durum"] = gruplar.durum_tasi(onceki, durum, siteler, secilen)
    if grup:
        cikti["grup"] = grup
    cikti["toplama_sn"] = round(time.time() - BASLANGIC)
    cikti["gemini_cagri"] = katalog.GEMINI_SAYAC.get("cagri", 0)
    deneme = bool(yalniz or os.environ.get("AYIKLA"))
    if toplam == 0 and urunler and not deneme:
        print("Hic fiyat toplanamadi; eski dosyalar korunuyor.", file=sys.stderr)
        sys.exit(1)
    if deneme:
        print("Deneme calismasi: dosyalar degistirilmedi.")
        return
    if kismi:
        cikti = kismi_birlestir(onceki, cikti, kismi)
    yaz(fiyat_yolu, cikti)
    yaz(gecmis_yolu, gecmis)
    yaz(ak_yolu, ak_adres)
    yaz(katalog_yolu, katalog_onb)
    yaz(sosyal_yolu, sosyal_onb)
    # Kataloglar sekmesi: yalniz aktif katalog urunleri; bitenler aylik arsive
    try:
        n_aktif, n_dusen = aktif.aktif_yaz(KOK, katalog_onb, cikti.get("bim_aktuel"), sosyal_onb,
                                           oku(os.path.join(KOK, "sosyal.json"), {}).get("hesaplar", []),
                                           simdi.strftime("%Y-%m-%d"), zaman, brosur_ekleri)
        print(f"Aktif katalog: {n_aktif} katalog, {n_dusen} katalog arsive tasindi", flush=True)
    except Exception as e:  # aktif dosya yazilamasa da fiyatlar kaydedilsin
        print(f"Aktif katalog yazilamadi: {e}", file=sys.stderr)
    open("/tmp/topla-yazdi", "w").write("1")  # is akisi yalniz bu isaret varsa kaydeder


if __name__ == "__main__":
    main()
