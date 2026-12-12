#!/usr/bin/env python3
"""Kozmetik sitelerinin site haritasini ve urun sayfasi yapisini inceler (yalniz yazdirir)."""
import gzip, re, sys, urllib.request, json
UA = "Mozilla/5.0 (compatible; AkilliSepetFiyat/1.0; kisisel kullanim)"
def al(url):
    r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9"})
    with urllib.request.urlopen(r, timeout=30) as y:
        b = y.read()
        if url.endswith(".gz") or b[:2] == b"\x1f\x8b":
            b = gzip.decompress(b)
        return b.decode("utf-8", "replace"), y.status, y.headers.get("Content-Type")
SITELER = {"gratis": "https://www.gratis.com/sitemap.xml", "watsons": "https://www.watsons.com.tr/sitemap.xml",
           "rossmann": "https://www.rossmann.com.tr/sitemap.xml"}
ARA = sys.argv[1:] or ["piu", "marvis", "bee-beauty"]
for ad, url in SITELER.items():
    print("=====", ad)
    try:
        t, s, ct = al(url)
    except Exception as e:
        print("sitemap hata", e); continue
    locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", t)
    print("sitemap", s, ct, len(t), "loc", len(locs), locs[:8])
    urunler = []
    for l in locs[:40]:
        if l.endswith(".xml") or ".xml" in l:
            try:
                t2, s2, _ = al(l)
                l2 = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", t2)
                print("  alt", l, len(l2), l2[:2])
                urunler += l2
            except Exception as e:
                print("  alt hata", l, e)
        else:
            urunler.append(l)
    print("toplam url", len(urunler))
    bul = [u for u in urunler if any(a in u.lower() for a in ARA)]
    print("eslesen", len(bul), bul[:6])
    if bul:
        try:
            h, s3, ct3 = al(bul[0])
            print("sayfa", s3, ct3, len(h))
            for b in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', h, re.S)[:3]:
                print("  ldjson", b.strip()[:600])
            print("  fiyat izleri", re.findall(r'.{60}(?:\d{1,3}(?:\.\d{3})*,\d{2}\s*(?:TL|₺)|"price"\s*:\s*"?[\d.]+).{40}', h)[:6])
            print("  meta", re.findall(r'<meta[^>]+(?:price|product:)[^>]*>', h)[:6])
        except Exception as e:
            print("sayfa hata", e)
