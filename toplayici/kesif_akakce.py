#!/usr/bin/env python3
"""akakce.com/brosurler sayfalarini inceler (yalniz yazdirir): robots izni, erisim, urun/fiyat metni var mi.
Engel (403, dogrulama sayfasi) gorulurse durur; asilmaya calisilmaz."""
import re, sys, time, urllib.error, urllib.request, urllib.robotparser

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
    time.sleep(20)
    kod, h = al(yol)
    print("kod", kod, "boy", len(h), "TL:", len(re.findall(r"\bTL\b", h)), "img:", h.count("<img"))
    if kod != 200:
        print(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))[:400])
        break
    print("LINKLER", sorted(set(re.findall(r'href="((?:https://www\.akakce\.com)?/brosurler/[^"]*)"', h)))[:150])
    g = re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S)
    print("METIN", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " | ", g))[:3500])
    m = re.search(r"\d+,\d{2}\s*(?:<[^>]+>\s*)*TL", g)
    if m:
        print("HAM", re.sub(r"\s+", " ", g[max(0, m.start() - 2000):m.end() + 1500]))
    for x in re.findall(r'<script[^>]*ld\+json[^>]*>(.*?)</script>', h, re.S):
        print("LD", x[:800])
