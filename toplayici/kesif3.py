#!/usr/bin/env python3
"""Zincir marketlerin kendi sitelerini inceler (yalniz yazdirir): durum kodu, koruma basliklari, robots,
site haritasi, ana sayfadaki urun/aktuel/api izleri. Engel asilmaya calisilmaz; ayni kimlikle tek istek."""
import gzip, re, sys, time, urllib.request, urllib.error
UA = "Mozilla/5.0 (compatible; AkilliSepetFiyat/1.0; kisisel kullanim)"
def al(url):
    r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9", "Accept": "text/html,application/xml,*/*"})
    try:
        y = urllib.request.urlopen(r, timeout=25)
        kod, bas, b = y.status, y.headers, y.read()
    except urllib.error.HTTPError as e:
        kod, bas, b = e.code, e.headers, e.read()
    except Exception as e:
        return None, {}, str(e)[:150], url
    if b[:2] == b"\x1f\x8b":
        b = gzip.decompress(b)
    return kod, bas, b.decode("utf-8", "replace"), y.url if kod == 200 else url
for u in re.split(r",(?=https?://)", sys.argv[1].removeprefix("z:")):
    print("=====", u, flush=True)
    kod, bas, h, son = al(u)
    if kod is None:
        print("baglanti hatasi", h); continue
    iz = {k: bas.get(k) for k in ("server", "cf-ray", "x-akamai-transformed", "akamai-grn", "x-cache", "content-type", "set-cookie") if bas.get(k)}
    print("kod", kod, "son", son, "boy", len(h), {k: str(v)[:80] for k, v in iz.items()})
    if kod != 200:
        print(" govde", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))[:300])
    if "#ham" in u:
        for satir in re.findall(r".{0,200}(?:ajax|fetch\(|axios|url\s*:|\$\.(?:get|post)|api/|koopa_fiyat2_1a\"|data-url|/urun/).{0,300}", h):
            print(" JS", re.sub(r"\s+", " ", satir)[:500])
        print(" scriptler", re.findall(r'<script[^>]+src="([^"]+)"', h)[:30])
    for x in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', h, re.S):
        if '"Product"' in x or 'OfferCatalog' in x:
            print(" URUN-LD", re.sub(r"\s+", " ", x)[:1500])
    for m in list(re.finditer(r"D[üu]zce", h))[:3]:
        print(" DUZCE", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h[max(0, m.start() - 300):m.end() + 300])))
    if u.endswith("robots.txt"):
        print(h[:2500]); continue
    locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", h)
    if locs:
        print(" loc", len(locs), locs[:8])
    print(" ldjson", [x.strip()[:250] for x in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', h, re.S)][:2])
    print(" fiyat", [re.sub(r"\s+", " ", m) for m in re.findall(r'.{60}(?:\d{1,3}(?:\.\d{3})*,\d{2}\s*(?:TL|₺)|"price"\s*:\s*"?[\d.]+).{20}', h)][:5])
    print(" api", sorted(set(re.findall(r'https?://[a-z0-9.-]*(?:api|gateway|graphql|service|rio)[a-z0-9.-]*\.[a-z]{2,}[^"\'\s]{0,60}', h)))[:15])
    print(" linkler", sorted(set(re.findall(r'href="([^"#]{4,120})"', h)))[:60])
    time.sleep(2)
