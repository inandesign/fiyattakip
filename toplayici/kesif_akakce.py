#!/usr/bin/env python3
"""akakce.com/brosurler sayfalarini inceler (yalniz yazdirir): robots izni, erisim, urun/fiyat metni var mi.
Engel (403, dogrulama sayfasi) gorulurse durur; asilmaya calisilmaz."""
import base64, gzip, re, sys, time, urllib.error, urllib.request, urllib.robotparser

UA = "Mozilla/5.0 (compatible; AkilliSepetFiyat/1.0; kisisel kullanim)"
KOK = "https://www.akakce.com"


def al(yol):
    r = urllib.request.Request(KOK + yol, headers={"User-Agent": UA, "Accept-Language": "tr-TR,tr;q=0.9", "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(r, timeout=30) as y:
            return y.status, y.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


kod, robots = al("/robots.txt")
print("robots", kod, "boy", len(robots))
print(robots[:3000])
rp = urllib.robotparser.RobotFileParser()
rp.parse(robots.splitlines())
for i, yol in enumerate(sys.argv[1].split(",")):
    izin = rp.can_fetch("AkilliSepetFiyat", KOK + yol)
    print("=====", yol, "robots izni:", izin, flush=True)
    if not izin:
        continue
    time.sleep(12)
    kod, h = al(yol)
    print("kod", kod, "boy", len(h), "TL:", len(re.findall(r"\bTL\b", h)), "img:", h.count("<img"))
    if kod != 200:
        print(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))[:400])
        if kod != 404:
            break
        continue
    ham = gzip.compress(h.encode())
    print("HTML-GZ-B64", yol, base64.b64encode(ham).decode(), flush=True)
