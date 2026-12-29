#!/usr/bin/env python3
"""Tek bir magaza kaynagini dener, hicbir sey kaydetmez (yalniz yazdirir).
Kullanim: kesif.yml siteler=kaynak:w,o  (kodlar topla.MAGAZA_SITELERI'nden)"""
import collections, json, os, re, sys, time, urllib.robotparser

import topla

urunler = topla.oku(os.path.join(topla.KOK, "urunler.json"), {}).get("urunler", [])
for kod in sys.argv[1].split(","):
    site = topla.MAGAZA_SITELERI[kod]
    print("=====", kod, site["ad"], flush=True)
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(topla.istek(f"https://www.{site['alan']}/robots.txt", json_mu=False, kabul="text/plain,*/*").splitlines())
    ham = [a for h in site["haritalar"] for a in topla.site_haritasi(h, alt_filtre=site.get("alt_filtre"))]
    adresler = [a for a in dict.fromkeys(ham) if re.search(site["urun_deseni"], a)]
    print("harita", len(ham), "urun", len(adresler), "ornek", (adresler or ham)[:3], flush=True)
    say = collections.Counter()
    for u in urunler:
        e = topla.magaza_eslestir(u, adresler)
        if not e:
            say["uyan yok"] += 1
            continue
        adres = e[0][2]
        if not rp.can_fetch(topla.UA, adres):
            say["robots yasak"] += 1
            continue
        for deneme, bekle in enumerate((topla.SITE_BEKLE, 8)):
            time.sleep(bekle)
            t = time.time()
            try:
                h = topla.istek(adres, json_mu=False, deneme=1)
            except Exception as x:
                say["hata"] += 1
                print(u["id"], str(x)[-120:], flush=True)
                break
            r = topla.magaza_sayfasi(h)
            say[f"deneme{deneme + 1} {'fiyat' if r else 'yok'}"] += 1
            print(u["id"], deneme + 1, f"{time.time() - t:.1f}sn boy {len(h)} ld {h.count('ld+json')} tl {len(re.findall(r'[0-9],[0-9]{2} ?(?:TL|₺)', h))}",
                  json.dumps(r, ensure_ascii=False)[:230], adres[-60:], flush=True)
            if r:
                break
            print("   ", re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S)))[:200], flush=True)
    print("OZET", kod, dict(say), flush=True)
