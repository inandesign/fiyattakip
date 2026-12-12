#!/usr/bin/env python3
"""Market sitelerinin robots.txt, site haritasi ve urun sayfasi yapisini inceler (yalniz yazdirir)."""
import gzip, re, sys, json, time, urllib.request
UA = "Mozilla/5.0 (compatible; AkilliSepetFiyat/1.0; kisisel kullanim)"
def al(url, n=None):
    r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9", "Accept": "text/html,application/xml,*/*"})
    with urllib.request.urlopen(r, timeout=25) as y:
        b = y.read(n) if n else y.read()
        if b[:2] == b"\x1f\x8b":
            b = gzip.decompress(b)
        return b.decode("utf-8", "replace"), y.status, y.headers.get("Content-Type")
SITELER = sys.argv[1].split(",")
ARA = sys.argv[2].split(",") if len(sys.argv) > 2 else ["fairy", "kirlangic", "omo"]
for site in SITELER:
    kok = "https://" + site
    print("=====", site)
    try:
        rb, s, _ = al(kok + "/robots.txt")
        smaps = re.findall(r"(?im)^sitemap:\s*(\S+)", rb)
        dis = re.findall(r"(?im)^disallow:\s*(\S+)", rb)
        print("robots", s, "sitemaps", smaps[:6], "disallow", len(dis), dis[:25])
    except Exception as e:
        print("robots hata", e); smaps = []
    if not smaps:
        smaps = [kok + "/sitemap.xml"]
    urller = []
    for sm in smaps[:3]:
        try:
            t, s, ct = al(sm)
            locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", t)
            print(" sitemap", sm, s, len(locs), locs[:5])
            alt = [l for l in locs if ".xml" in l]
            if alt:
                for l in alt[:12]:
                    if not re.search(r"(?i)product|urun|prd|p-|sku|item", l) and len(alt) > 6:
                        continue
                    try:
                        t2, _, _ = al(l); l2 = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", t2)
                        print("  alt", l, len(l2), l2[:2]); urller += l2
                    except Exception as e:
                        print("  alt hata", l, e)
                    time.sleep(1)
            else:
                urller += locs
        except Exception as e:
            print(" sitemap hata", sm, e)
    print(" toplam", len(urller))
    bul = [u for u in urller if any(a in u.lower() for a in ARA)]
    print(" eslesen", len(bul), bul[:5])
    if bul:
        try:
            h, s3, ct3 = al(bul[0])
            print(" sayfa", s3, ct3, len(h))
            lds = re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', h, re.S)
            print(" ldjson", len(lds), [x.strip()[:300] for x in lds if "Product" in x][:1])
            print(" fiyat izleri", re.findall(r'.{50}(?:\d{1,3}(?:\.\d{3})*,\d{2}\s*(?:TL|₺)|"price"\s*:\s*"?[\d.]+).{30}', h)[:4])
        except Exception as e:
            print(" sayfa hata", e)
    time.sleep(2)
