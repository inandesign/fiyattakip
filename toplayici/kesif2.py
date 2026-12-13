import gzip, re, sys, urllib.request
UA = "Mozilla/5.0 (compatible; AkilliSepetFiyat/1.0; kisisel kullanim)"
def al(url):
    r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9"})
    with urllib.request.urlopen(r, timeout=25) as y:
        b = y.read()
        if b[:2] == b"\x1f\x8b": b = gzip.decompress(b)
        return b.decode("utf-8", "replace")
for u in re.split(r",(?=https?://)", sys.argv[1]):
    print("=====", u)
    try:
        h = al(u)
    except Exception as e:
        print("hata", e); continue
    print("boy", len(h), "loc", len(re.findall(r"<loc>", h)), re.findall(r"<loc>\s*([^<]+?)\s*</loc>", h)[:3])
    for k in [a[7:] for a in sys.argv[2].split(",") if a.startswith("BAGLAM:")]:
        i = h.find(k)
        print("BAGLAM", k, re.sub(r"\s+", " ", h[max(0, i - 2500):i + 800]) if i >= 0 else "yok")
    for k in (sys.argv[2].split(",") if len(sys.argv) > 2 else ["price", "Price", "fiyat", "TL", "₺"]):
        print(k, [m for m in re.findall(r'.{70}' + re.escape(k) + r'.{50}', h)][:4])
    print("linkler", sorted(set(re.findall(r'href="([^"]*(?:katalog|brosur|incele)[^"]*)"', h)))[:40])
    print("resimler", re.findall(r'(?:src|data-src)="([^"]+\.(?:jpe?g|png|webp|pdf)[^"]*)"', h)[:30])
    print("pdf", re.findall(r'[^"\' ]+\.pdf', h)[:10])
    print("robots-ua", re.findall(r'(?is)user-agent:\s*\*(.{0,400})', h)[:1])
