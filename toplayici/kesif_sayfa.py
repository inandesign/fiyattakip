#!/usr/bin/env python3
"""Verilen sayfalari inceler (yalniz yazdirir): robots izni, durum kodu, metin/fiyat izi ve sikistirilmis HTML.
Engel (403, dogrulama sayfasi) gorulen site birakilir; asilmaya calisilmaz.
Kullanim: kesif.yml siteler=sayfa:https://site/yol,https://site2/yol"""
import base64, gzip, re, sys, time, urllib.error, urllib.request, urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

UA = "Mozilla/5.0 (compatible; AkilliSepetFiyat/1.0; kisisel kullanim)"


def al(url):
    r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9", "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(r, timeout=30) as y:
            return y.status, y.read().decode("utf-8", "replace"), y.url
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), url
    except Exception as e:
        return 0, str(e)[:200], url


def site(adresler):
    """Bir sitenin sayfalari sirayla, aralikli okunur."""
    out, kok = [], "{0.scheme}://{0.netloc}".format(urlsplit(adresler[0]))
    kod, robots, _ = al(kok + "/robots.txt")
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(robots.splitlines() if kod == 200 else [])
    for url in adresler:
        izin = rp.can_fetch("AkilliSepetFiyat", url) if kod == 200 else None
        out.append(f"===== {url} robots {kod} izin {izin}")
        if izin is False:
            continue
        time.sleep(12)
        k, h, son = al(url)
        duz = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S)))
        out.append(f"kod {k} son {son} boy {len(h)} fiyat {len(re.findall(r'[0-9]+,[0-9]{2} *(?:TL|₺)', duz))} img {h.count('<img')} | {duz[:300]}")
        if k == 200:
            out.append(f"HTML-GZ-B64 {url} " + base64.b64encode(gzip.compress(h.encode())).decode())
        elif k != 404:
            break
    return "\n".join(out)


gruplar = {}
for u in sys.argv[1].split(","):
    gruplar.setdefault(urlsplit(u).netloc, []).append(u)
with ThreadPoolExecutor(8) as havuz:
    for metin in havuz.map(site, gruplar.values()):
        print(metin, flush=True)
