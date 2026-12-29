"""Marketin kendi sitesindeki PDF kataloglari (simdilik Zirhli Gross).

PDF'ler sitede ay klasorune yuklenir (wp-content/uploads/2026/12/..., sonra 2027/01/...). Klasor adi tahmin
edilmez: "Kataloglar" sayfasi gecerli her katalogun sayfasina, o sayfa da PDF'e baglanti verir; klasor ya da dosya
adi degisse de baglanti izlenir. Bolgesel kataloglar da alinir, hangi magazalarda gecerli oldugu basliga yazilir.
Kayitlar okatalog brosurleriyle ayni onbellege (veri/katalog.json) "kaynak" alaniyla yazilir.
"""
import html as htmlmod, os, re, time
from datetime import datetime
from urllib.parse import urljoin

import katalog

ZIRHLI = "https://www.zirhlitoptanmarket.com"
AYLAR = {"ocak": 1, "şubat": 2, "mart": 3, "nisan": 4, "mayıs": 5, "haziran": 6, "temmuz": 7,
         "ağustos": 8, "eylül": 9, "ekim": 10, "kasım": 11, "aralık": 12}


def _metin(h):
    return re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"<[^>]+>", " ", h or ""))).strip()


def tarih_araligi(s):
    """'25 Aralık 2026 – 3 Ocak 2027' -> (2026-12-25, 2027-01-03); ilk tarihte ay/yil yazmayabilir."""
    m = re.search(r"(\d{1,2})(?:\s+([^\W\d_]+))?(?:\s+(\d{4}))?\s*[-–—]\s*(\d{1,2})\s+([^\W\d_]+)\s+(\d{4})", s or "")
    if not m:
        return None, None
    g1, a1, y1, g2, a2, y2 = m.groups()
    ay = lambda a: AYLAR.get(a.replace("I", "ı").replace("İ", "i").lower())
    ay2 = ay(a2)
    ay1 = ay(a1) if a1 else ay2
    if not ay1 or not ay2:
        return None, None
    yil1 = int(y1) if y1 else int(y2) - (1 if ay1 > ay2 else 0)
    try:
        return (datetime(yil1, ay1, int(g1)).strftime("%Y-%m-%d"), datetime(int(y2), ay2, int(g2)).strftime("%Y-%m-%d"))
    except ValueError:
        return None, None


def zirhli_listesi(html):
    """Kataloglar sayfasindaki kartlar: [{id, magaza, kod, kaynak, baslik, bas, bit, sayfa}] (pdf sonra eklenir)"""
    out = []
    for p in re.findall(r'<article class="kk\b.*?</article>', html, re.S):
        bag = re.search(r'<h3>\s*<a href="([^"]+)"[^>]*>(.*?)</a>', p, re.S)
        tarih = re.search(r'class="kk-tarih".*?<span>(.*?)</span>', p, re.S)
        if not bag:
            continue
        sayfa = urljoin(ZIRHLI + "/", htmlmod.unescape(bag.group(1)))
        if not sayfa.startswith(ZIRHLI + "/kataloglar/"):
            continue
        kapsam = re.search(r'class="cip-kapsam".*?</span>', p, re.S)
        kapsam = _metin("<" + kapsam.group(0)) if kapsam else ""
        bas, bit = tarih_araligi(_metin(tarih.group(1)) if tarih else "")
        out.append({"id": "zirhli:" + sayfa.rstrip("/").rsplit("/", 1)[-1], "magaza": "Zırhlı Gross", "kod": "zg",
                    "kaynak": "zirhlitoptanmarket.com", "bas": bas, "bit": bit, "sayfa": sayfa,
                    "baslik": _metin(bag.group(2)) + (f" ({kapsam})" if kapsam else "")})
    return out


def pdf_adresi(html):
    """Katalog sayfasindaki PDF baglantisi; hangi ay klasorunde oldugu fark etmez."""
    m = re.search(r'href="([^"]+\.pdf(?:\?[^"]*)?)"', html, re.I)
    adres = urljoin(ZIRHLI + "/", htmlmod.unescape(m.group(1))) if m else ""
    return adres if adres.startswith(ZIRHLI + "/") else None


def zirhli_guncelle(onbellek, bugun, durum):
    """Zirhli'nin gecerli kataloglarini onbellege ekler; yeni PDF bir kez Gemini ile okunur."""
    anahtar = os.environ.get("GEMINI_API_KEY", "").strip().strip('"').strip("'").strip()
    try:
        html = katalog._al(ZIRHLI + "/kataloglar/", "text/html")
        liste = zirhli_listesi(html)
        if not liste and "kk-izgara" in html:
            raise RuntimeError("sayfa yapısı değişmiş, katalog kartı okunamadı")
    except Exception as e:
        durum["hata"] += 1
        durum["hatalar"].append(f"liste: {e}"[:200])
        print(f"zirhli kataloglar okunamadi: {e}", flush=True)
        return
    print(f"zirhlitoptanmarket.com: {len(liste)} katalog", flush=True)
    for k in liste:
        if k["bit"] and k["bit"] < bugun:
            continue
        try:
            time.sleep(1)
            k["pdf"] = pdf_adresi(katalog._al(k["sayfa"], "text/html"))
            if not k["pdf"]:
                raise RuntimeError("katalog sayfasında PDF bağlantısı yok")
        except Exception as e:
            durum["hata"] += 1
            durum["hatalar"].append(f"{k['baslik']}: {e}"[:200])
            continue
        kayit = onbellek.get(k["id"])
        if kayit and kayit.get("urunler") is not None and kayit.get("pdf") == k["pdf"] and not kayit.get("kalan"):
            kayit.update(k)
            durum["basarili"] += 1  # daha once okunmus ve hala gecerli katalog
            continue
        if not kayit:
            onbellek[k["id"]] = dict(k, urunler=None)
        if not anahtar:
            continue
        if not katalog._oku_kaydet(onbellek, k, anahtar, durum, son_deneme=False):
            time.sleep(60)
            katalog._oku_kaydet(onbellek, k, anahtar, durum, son_deneme=True)
