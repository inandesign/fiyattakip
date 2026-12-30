"""Brosur urunlerini yazi olarak yayimlayan siteler (yapay zeka gerekmez).

  - tkkoop.com.tr/haftalik-kampanyalar: Tarim Kredi Koop Market'in kendi kampanya sayfasi
  - akakce.com/brosurler: sitesi okunamayan ya da az okunan marketlerin (sehirler.json "akakce_brosur") brosurleri

Iki sitenin robots.txt'i de bu sayfalara izin veriyor. Bu dosya yalniz sayfa cozer; indirme topla.py'dedir.
"""
import html as htmlmod
import json
import re
import unicodedata

TKKOOP = "https://www.tkkoop.com.tr/haftalik-kampanyalar"
AKAKCE = "https://www.akakce.com"
# akakce brosur sayfasindaki market adi -> (uygulamadaki market kodu, gorunen ad)
AKAKCE_MARKET = {"a101": ("a", "A101"), "carrefoursa": ("c", "CarrefourSA"), "sok": ("s", "ŞOK"), "watsons": ("w", "Watsons"),
                 "migros": ("m", "Migros"), "yunusmarket": ("y", "Yunus Market"), "filemarket": ("f", "File Market"),
                 "hakmar": ("k", "Hakmar"), "ozkuruslargida": ("oz", "Özkuruşlar"),
                 "zirhlitoptanmarket": ("zg", "Zırhlı Gross"), "rossmann": ("r", "Rossmann")}
AY_KISA = {"oca": 1, "şub": 2, "mar": 3, "nis": 4, "may": 5, "haz": 6, "tem": 7, "ağu": 8, "eyl": 9, "eki": 10, "kas": 11, "ara": 12}
# Marka gibi gorunup urun turu olan ilk kelimeler (brosur okumalarinda marka alanina yazilabiliyor)
MARKA_DEGIL = {"dana", "kuzu", "pilic", "cam", "ahsap", "oyuncak", "yilbasi", "kutu", "led", "ledli", "desenli", "seramik", "organik",
               "yerli", "ithal", "donuk", "elma", "armut", "muz", "patates", "sogan", "portakal", "erkek", "kadin", "cocuk", "bebek",
               "kabak", "kabak cekirdegi", "figurlu", "karisik", "siyah", "beyaz", "sari", "kirmizi", "dondurulmus", "kristal", "parti"}
# Brosurlerde sik gecen ama urun listelerimizde henuz olmayan markalar
EK_MARKALAR = ("Tarım Kredi", "Avşar", "Freşa", "Tadım", "Uçar", "Beypiliç", "Banvit", "Keskinoğlu", "Şenpiliç", "Bakpiliç", "Aspiliç",
               "Erpiliç", "Köytav", "Aydoğdu", "Doyfarm", "Kuzuoğlu", "Asi", "Wilkinson Sword", "Harras", "Abalı", "Tahsildaroğlu",
               "Cola Turka", "Maylo", "Halk", "Daycare", "Ecco", "Actisoft", "Parodontax", "Kızılay", "Uludağ", "Sırma", "First Sensations")


def sade(s):
    s = unicodedata.normalize("NFD", (s or "").replace("İ", "i").replace("I", "i").replace("ı", "i").lower())
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in s if unicodedata.category(c) != "Mn")).strip()


def sayi(s):
    """'1.399,00' -> 1399.0"""
    try:
        return round(float(re.sub(r"[^\d,]", "", s or "").replace(",", ".")), 2)
    except ValueError:
        return 0.0


# ---------------- marka ----------------

def marka_sozlugu(adlar):
    """Bilinen marka adlari -> {sade ad: yazilis}. Ilk yazilis korunur, tamami buyuk harfse duzgun yazilana birakir."""
    out = {}
    for ad in [*EK_MARKALAR, *adlar]:
        s, ad = sade(ad), (ad or "").strip()
        if len(s) < 2 or s in MARKA_DEGIL or s.split()[0] in MARKA_DEGIL or s.isdigit():
            continue
        if s not in out or (out[s].isupper() and len(out[s]) > 3 and not ad.isupper()):
            out[s] = ad
    return out


def marka_ayir(ad, sozluk):
    """'Eti Lifalif Yulaf Ezmesi' -> ('Eti', 'Lifalif Yulaf Ezmesi'). Bilinen marka yoksa ('', ad)."""
    kel = ad.split()
    for n in range(1, min(4, len(kel) - 1) + 1):  # en kisa ad: "Ülker Sürmix ..." Ülker altinda toplansin
        m = sozluk.get(sade(" ".join(kel[:n])))
        if m:
            return m, " ".join(kel[n:])
    return "", ad


# ---------------- miktar ----------------

BIRIM_YAZ = {"l": "L", "lt": "L", "ml": "ml", "kg": "kg", "g": "g", "gr": "g", "ad": "adet", "adet": "adet", "parca": "parça"}
SON_MIKTAR = re.compile(r"\s*\(?((?:\d+\s*[x*×]\s*)?\d+(?:[.,]\d+)?(?:\s*-\s*\d+)?)\s*(kg|gr|g|ml|lt|l)\.?\)?$", re.I)
SON_ADET = re.compile(r"\s+(\d+)\s*['’?]?\s*(?:l[iıuü]|adet|ad)\.?$", re.I)
SON_KG = re.compile(r"\s+(?:TL\s*/\s*)?kg\.?$", re.I)


def miktar_ayir(ad):
    """Addaki son miktari ayirir: ('Dalin Şampuan 400 ml') -> ('Dalin Şampuan', '400 ml', kg_fiyati_mi)."""
    ad = ad.strip()
    m = SON_MIKTAR.search(ad)
    if m and ("-" in m.group(1) or ad[:m.start(1)].endswith("/")):
        return ad, "", False  # "350-500 g", "65/70 g": cesitlere gore degisen boyut, tek miktar yazilmaz
    if m and m.start() > 0:
        sayisi = re.sub(r"\s*[x*×]\s*", " x ", m.group(1), flags=re.I)
        return ad[:m.start()].rstrip(" -"), f"{sayisi} {BIRIM_YAZ[m.group(2).lower()]}", False
    m = SON_ADET.search(ad)
    if m:
        return ad[:m.start()], f"{m.group(1)} adet", False
    m = SON_KG.search(ad)
    if m:
        return ad[:m.start()], "1 kg", True
    m = re.search(r"(?<![\d/.,-])(\d+(?:[.,]\d+)?)\s*(kg|gr|g|ml|lt|l)\s+(?:çeşitleri|çeşit|pet|cam|şişe|kutu)\b", ad, re.I)
    if m:
        return ad, f"{m.group(1)} {BIRIM_YAZ[m.group(2).lower()]}", False
    return ad, "", False


def slug_miktar(slug):
    """Tarim Kredi urun adresindeki miktar: (miktar, kesin_mi). Adreste ondalik ayraci kayboluyor
    ('144-l' = 1,44 L, '25-l' = 2,5 L): iki ve daha cok haneli litre/kilo ile 1000 ustu g/ml kesin sayilmaz."""
    m = re.search(r"(?:-(\d+)-x)?-(\d+)-(kg|gr|g|ml|lt|l|adet|ad|parca)(?:-pet)?$", slug)
    if not m:
        return ("1 kg", True) if slug.endswith("-kg") else ("", True)
    n, birim = int(m.group(2)), BIRIM_YAZ[m.group(3)]
    kesin = not ((birim in ("L", "kg") and n >= 10) or (birim in ("g", "ml") and n >= 1000))
    return (f"{m.group(1)} x " if m.group(1) else "") + f"{n} {birim}", kesin


# ---------------- Tarim Kredi Koop Market ----------------

def tkkoop_kampanyalar(html):
    """Kampanya sayfalarinin adresleri (or. .../haftalik-kampanyalar/yilbasi-kampanyasi)."""
    return list(dict.fromkeys(re.findall(r'href="(' + re.escape(TKKOOP) + r'/[a-z0-9-]+)"', html)))


def tkkoop_baslik(html):
    m = re.search(r"<title>\s*([^<]+?)\s*</title>", html)
    return re.sub(r"\s*-\s*KOOP MARKET\s*$", "", htmlmod.unescape(m.group(1))) if m else ""


def tkkoop_urunleri(html, sozluk, baslik_yaz):
    """Kampanya sayfasindaki urun kartlari. miktar_kesin False ise miktar urun sayfasindan bakilmali."""
    out, gor = [], set()
    for blok in re.split(r'<div class="product-card\b', html)[1:]:
        a = re.search(r'href="(https://www\.tkkoop\.com\.tr/urun/([^"]+))"\s+title="([^"]*)"', blok)
        f = re.search(r'class="ss_urun52">\s*<div>\s*([\d.]+)\s*,?\s*<span>\s*(\d{1,2})\s*</span>', blok)
        if not a or not f or a.group(1) in gor:
            continue
        gor.add(a.group(1))
        fiyat = sayi(f"{f.group(1)},{f.group(2)}")
        if fiyat <= 0:
            continue
        ad = re.sub(r"\s+", " ", htmlmod.unescape(a.group(3))).strip()
        ad = re.sub(r"^TK[SB]?\s+", "TARIM KREDİ ", ad)
        govde, m_ad, kg = miktar_ayir(ad)
        m_slug, kesin = slug_miktar(a.group(2))
        # Coklu paket adreste daha guvenilir ("200 CL 12 LI" / 12-x-200-ml); yoksa once addaki, sonra adresteki miktar
        if " x " in m_slug and kesin:
            miktar = m_slug
        elif m_ad and not m_ad.endswith("adet") and not kg:
            miktar, kesin = m_ad, True
        else:
            miktar = m_slug or m_ad
        govde = re.sub(r"\s+\d+\s*[xX]$", "", govde)
        marka, urun = marka_ayir(baslik_yaz(govde), sozluk)
        o = {"marka": marka, "urun": urun, "miktar": miktar, "fiyat": fiyat, "url": a.group(1), "miktar_kesin": kesin}
        if a.group(2).endswith("-kg") and not re.search(r"\d-kg$", a.group(2)):
            o["kosul"] = "kg fiyatı"
        out.append(o)
    return out


def tkkoop_sayfa_miktari(html):
    """Urun sayfasindaki tam ad ('BİNGO SOFT SENSITIVE KNS 1,44 L') -> '1,44 L'"""
    m = re.search(r'class="u_bilgi_2">\s*([^<]+?)\s*</div>', html)
    return miktar_ayir(htmlmod.unescape(m.group(1)))[1] if m else ""


# ---------------- akakce brosurleri ----------------

def _astro(v):
    """Astro'nun [tur, deger] kodlamasini duz veriye cevirir (0: deger/nesne, 1: liste)."""
    tur, x = v[0], v[1] if len(v) > 1 else None
    if tur == 0:
        return {k: _astro(y) for k, y in x.items()} if isinstance(x, dict) else x
    return [_astro(y) for y in x] if tur == 1 else x


def _nesneler(o, anahtar):
    """Ic ice veride 'anahtar' alanini tasiyan nesneler."""
    if isinstance(o, dict):
        if anahtar in o:
            yield o
        o = list(o.values())
    if isinstance(o, list):
        for x in o:
            yield from _nesneler(x, anahtar)


def _props(html, iz):
    for p in re.findall(r'\bprops="([^"]*)"', html):
        if iz in p:
            yield {k: _astro(v) for k, v in json.loads(htmlmod.unescape(p)).items()}


def _kisa_tarih(s):
    """'24 Ara 2026' -> '2026-12-24'"""
    m = re.match(r"(\d{1,2})\s+(\S{3})\S*\s+(\d{4})$", (s or "").strip())
    ay = AY_KISA.get(m.group(2).lower()) if m else None
    return f"{m.group(3)}-{ay:02d}-{int(m.group(1)):02d}" if ay else None


def akakce_listesi(html, market):
    """Market sayfasindaki guncel brosurler: [{id, baslik, bas, bit, sayfa}]"""
    out = {}
    for p in _props(html, "brochureUrl"):
        for b in _nesneler(p, "brochureUrl"):
            if b.get("vdNameUrlForm") == market and b.get("brochureId"):
                out[str(b["brochureId"])] = {"id": str(b["brochureId"]), "baslik": b.get("brochureName") or "",
                                             "bas": _kisa_tarih(b.get("startDate")), "bit": _kisa_tarih(b.get("endDate")),
                                             "sayfa": AKAKCE + b["brochureUrl"]}
    return list(out.values())


def akakce_urunleri(html, sozluk):
    """Brosur sayfasindaki isaretli urunler (ad + brosur fiyati). Sayfa brosur sayfasi degilse None."""
    for p in _props(html, "broDetailPages"):
        for v in _nesneler(p, "pages"):
            out, gor = [], set()
            for no, sayfa in enumerate(v["pages"] or [], 1):
                for c in sayfa.get("clips") or []:
                    ad = re.sub(r"\s+", " ", c.get("name") or "").strip()
                    fiyat = sayi(c.get("priceFormatted"))
                    if not ad or fiyat <= 0 or (ad, fiyat) in gor:
                        continue
                    gor.add((ad, fiyat))
                    govde, miktar, kg = miktar_ayir(ad)
                    marka, urun = marka_ayir(govde, sozluk)
                    if not marka:  # '/peynir/harras.html' : akakce'nin marka sayfasi
                        ms = re.match(r"/[a-z0-9-]+/([a-z0-9-]+)\.html", c.get("productUrl") or "")
                        n = len(ms.group(1).split("-")) if ms else 0
                        if ms and len(govde.split()) > n and sade(" ".join(govde.split()[:n])) == ms.group(1).replace("-", " "):
                            marka, urun = " ".join(govde.split()[:n]), " ".join(govde.split()[n:])
                    o = {"marka": marka, "urun": urun, "miktar": miktar, "fiyat": fiyat, "sayfa": no}
                    if kg:
                        o["kosul"] = "kg fiyatı"
                    if "/en-ucuz-" in (c.get("productUrl") or ""):
                        o["url"] = AKAKCE + c["productUrl"].split("?")[0]
                    out.append(o)
            return out
    return None
