#!/usr/bin/env python3
"""Akilli Sepet fiyat toplayici.

Gunde iki kez GitHub Actions'ta calisir. urunler.json'daki urunleri
sehirler.json'daki sehirler icin arar, sonucu veri/fiyatlar.json'a,
gecmisi veri/gecmis.json'a yazar.

Kaynaklar:
  1) Market Fiyati (TUBITAK, marketfiyati.org.tr): A101, BIM, SOK, Migros,
     CarrefourSA, Tarim Kredi, Hakmar. Sehre gore (konum + mesafe) arar.
  2) akakce.com urun sayfasi (istege bagli, urunde "akakce" adresi varsa):
     kozmetik ve online siteler. Hiz siniri oldugu icin urunler arasi bekler.

Yalniz Python standart kutuphanesi kullanir; kurulum gerekmez.
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TR = timezone(timedelta(hours=3))
UA = "AkilliSepetFiyat/1.0 (kisisel kullanim; gunde 2 istek dalgasi)"
MF_API = "https://api.marketfiyati.org.tr/api/v2"
MF_BEKLE = float(os.environ.get("MF_BEKLE", "2"))        # saniye, istekler arasi
AK_BEKLE = float(os.environ.get("AKAKCE_BEKLE", "45"))   # saniye, akakce istekleri arasi
GECMIS_UZUNLUK = 60  # her urun-market icin son 60 olcum (30 gun)

# Kaynaktaki market adini uygulamadaki market koduna cevirir.
MARKET_KODU = [
    ("a101", "a"), ("bim", "b"), ("sok", "s"), ("migros", "m"),
    ("carrefour", "c"), ("tarim", "t"), ("tkk", "t"), ("hakmar", "k"),
    ("gratis", "g"), ("watsons", "w"), ("rossmann", "r"),
    ("trendyol", "ty"), ("hepsiburada", "hb"), ("amazon", "az"), ("n11", "n1"),
    ("getir", "gt"), ("ozdilek", "o"), ("file", "f"), ("yunus", "y"),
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
    if marka_kel and not any(k in metin for k in marka_kel):
        return None
    for z in urun.get("zorunlu", []):
        if not any(sade(alt) in metin for alt in z.split("|")):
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


def istek(url, veri=None, bekle_hatada=5, deneme=2, json_mu=True):
    son = None
    for i in range(deneme):
        try:
            govde = json.dumps(veri).encode() if veri is not None else None
            r = urllib.request.Request(url, data=govde, headers={
                "User-Agent": UA,
                "Content-Type": "application/json",
                "Accept": "application/json" if json_mu else "text/html",
                "Accept-Language": "tr-TR,tr;q=0.9",
            })
            with urllib.request.urlopen(r, timeout=20) as yanit:
                ham = yanit.read().decode("utf-8", "replace")
                return json.loads(ham) if json_mu else ham
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            son = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (403, 404):
                break
            time.sleep(bekle_hatada * (i + 1))
    raise RuntimeError(f"{url}: {son}")


# ---------------- Market Fiyati ----------------

def mf_ara(urun, sehir):
    konum = {"latitude": sehir["enlem"], "longitude": sehir["boylam"],
             "distance": sehir.get("mesafe_km", 15)}
    if urun.get("mf_id"):
        yanit = istek(f"{MF_API}/searchByIdentity",
                      {"identity": urun["mf_id"], "identityType": "id", **konum})
    elif urun.get("barkod"):
        yanit = istek(f"{MF_API}/searchByIdentity",
                      {"identity": urun["barkod"], "identityType": "barcode", **konum})
    else:
        yanit = istek(f"{MF_API}/search", {"keywords": urun["ara"], "pages": 0, "size": 24, **konum})
        if not (yanit or {}).get("content"):
            # Ikinci deneme: yalniz marka + zorunlu kelimeler
            kisa = " ".join([urun["marka"]] + [z.split("|")[0] for z in urun.get("zorunlu", [])])
            if sade(kisa) != sade(urun["ara"]):
                time.sleep(MF_BEKLE)
                yanit = istek(f"{MF_API}/search", {"keywords": kisa, "pages": 0, "size": 24, **konum})
    adaylar = []
    for c in (yanit or {}).get("content", []) or []:
        baslik = c.get("title", "")
        if c.get("refinedVolumeOrWeight") and not miktar(baslik):
            baslik += " " + str(c["refinedVolumeOrWeight"])
        if urun.get("mf_id") or urun.get("barkod"):
            p = (1.0, 0, miktar(baslik))
        else:
            p = puanla(urun, baslik, c.get("brand"))
        if p is None or p[0] < 0.5:
            continue
        adaylar.append((p, c))
    if not adaylar:
        if os.environ.get("AYIKLA"):
            for c in ((yanit or {}).get("content") or [])[:4]:
                print(f"  aday {urun['id']}: {c.get('brand')} | {c.get('title')} | {c.get('refinedVolumeOrWeight')}", flush=True)
        return None
    # Once ayni boyut, sonra en yakin boyut, sonra en yuksek puan
    adaylar.sort(key=lambda x: (x[0][1], -x[0][0]))
    (puan, fark, onlarin), en_iyi = adaylar[0]
    bizim = miktar(urun.get("boyut", ""))
    olcek = (bizim[1] / onlarin[1]) if (fark and bizim and onlarin and onlarin[1]) else None
    marketler = {}
    for d in en_iyi.get("productDepotInfoList", []) or []:
        kod = market_kodu(d.get("marketAdi") or d.get("depotName"))
        fiyat = d.get("price")
        if not isinstance(fiyat, (int, float)) or fiyat <= 0:
            continue
        if kod not in marketler or fiyat < marketler[kod]["fiyat"]:
            marketler[kod] = {"fiyat": round(float(fiyat), 2), "sube": d.get("depotName"),
                              "birim_fiyat": d.get("unitPrice"), "zaman": d.get("indexTime"),
                              "kaynak": "marketfiyati"}
            if olcek:
                # Paket boyutu farkli: fiyati bizim boyuta gore olcekle (birim fiyat esitligi)
                marketler[kod]["paket_fiyati"] = marketler[kod]["fiyat"]
                marketler[kod]["fiyat"] = round(float(fiyat) * olcek, 2)
                marketler[kod]["farkli_boyut"] = en_iyi.get("refinedVolumeOrWeight") or True
    return {"eslesen": en_iyi.get("title"), "mf_id": en_iyi.get("id"), "puan": puan,
            "farkli_boyut": bool(olcek), "marketler": marketler}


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
            sonuc[kod] = {"fiyat": round(f, 2), "kaynak": "akakce"}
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


# ---------------- ana akis ----------------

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


def main():
    urunler = oku(os.path.join(KOK, "urunler.json"), {}).get("urunler", [])
    sehirler = oku(os.path.join(KOK, "sehirler.json"), {}).get("sehirler", [])
    fiyat_yolu = os.path.join(KOK, "veri", "fiyatlar.json")
    gecmis_yolu = os.path.join(KOK, "veri", "gecmis.json")
    onceki = oku(fiyat_yolu, {})
    gecmis = oku(gecmis_yolu, {})
    simdi = datetime.now(TR)
    zaman = simdi.strftime("%Y-%m-%dT%H:%M")
    yalniz = set(filter(None, os.environ.get("YALNIZ_URUN", "").split(",")))
    if yalniz:
        urunler = [u for u in urunler if u["id"] in yalniz]

    durum = {"marketfiyati": {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []},
             "akakce": {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}}
    cikti = {"guncelleme": zaman, "dilim": "sabah" if simdi.hour < 13 else "aksam",
             "sehirler": {}, "online": {}, "eslesmeler": {}, "durum": durum}

    ardisik_hata = 0
    for sehir in sehirler:
        ad = sehir["ad"]
        sehir_cikti = cikti["sehirler"].setdefault(ad, {})
        for u in urunler:
            if ardisik_hata >= 5:  # kaynak calismiyor: bosuna beklemeyelim
                r = None
                eski = (onceki.get("sehirler", {}).get(ad, {}) or {}).get(u["id"])
                if eski:
                    sehir_cikti[u["id"]] = {k: dict(v, eski=True) for k, v in eski.items()}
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
                    sehir_cikti[u["id"]] = {k: dict(v, eski=True) for k, v in eski.items()}
                time.sleep(MF_BEKLE)
                continue
            if r and r["marketler"]:
                print(f"{ad}/{u['id']}: {r['eslesen']} -> {len(r['marketler'])} market", flush=True)
                durum["marketfiyati"]["basarili"] += 1
                sehir_cikti[u["id"]] = r["marketler"]
                cikti["eslesmeler"].setdefault(u["id"], {"eslesen": r["eslesen"], "mf_id": r["mf_id"],
                                                         "puan": r["puan"], "farkli_boyut": r["farkli_boyut"]})
            else:
                durum["marketfiyati"]["bulunamadi"] += 1
            time.sleep(MF_BEKLE)
        print(f"{ad}: {len(sehir_cikti)}/{len(urunler)} urun", flush=True)

    ak_urunler = [u for u in urunler if u.get("akakce", "").startswith("https://www.akakce.com/")]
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
                cikti["online"][u["id"]] = {k: dict(v, eski=True) for k, v in eski.items()}
            continue
        if r:
            durum["akakce"]["basarili"] += 1
            cikti["online"][u["id"]] = r
        else:
            durum["akakce"]["bulunamadi"] += 1

    # Onceki olcumu ekle (uygulamadaki yukari/asagi oklar icin) ve gecmisi guncelle.
    def isle(anahtar, tablo, onceki_tablo):
        for uid, mk in tablo.items():
            for kod, v in mk.items():
                o = (onceki_tablo.get(uid) or {}).get(kod)
                if o and not v.get("eski"):
                    v["onceki"] = o.get("fiyat")
                if not v.get("eski"):
                    seri = gecmis.setdefault(anahtar, {}).setdefault(uid, {}).setdefault(kod, [])
                    if not seri or seri[-1][0] != zaman:
                        seri.append([zaman, v["fiyat"]])
                    del seri[:-GECMIS_UZUNLUK]

    for ad, tablo in cikti["sehirler"].items():
        isle(ad, tablo, onceki.get("sehirler", {}).get(ad, {}))
    isle("online", cikti["online"], onceki.get("online", {}))

    toplam = sum(durum[k]["basarili"] for k in durum)
    print(json.dumps(durum, ensure_ascii=False, indent=1))
    deneme = bool(yalniz or os.environ.get("AYIKLA"))
    if toplam == 0 and urunler and not deneme:
        print("Hic fiyat toplanamadi; eski dosyalar korunuyor.", file=sys.stderr)
        sys.exit(1)
    if deneme:
        print("Deneme calismasi: dosyalar degistirilmedi.")
        return
    yaz(fiyat_yolu, cikti)
    yaz(gecmis_yolu, gecmis)


if __name__ == "__main__":
    main()
