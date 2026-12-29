#!/usr/bin/env python3
"""Secilen magaza sitelerini gercek toplayici koduyla dener, hicbir sey kaydetmez (yalniz yazdirir).
Kullanim: kesif.yml siteler=kaynak:w,o  (kodlar topla.MAGAZA_SITELERI'nden)"""
import json, os, sys

import topla

kodlar = sys.argv[1].split(",")
topla.MAGAZA_SITELERI = {k: topla.MAGAZA_SITELERI[k] for k in kodlar}
topla.kullanici_siteleri = lambda: {}
urunler = topla.oku(os.path.join(topla.KOK, "urunler.json"), {}).get("urunler", [])
for u in topla.oku(os.path.join(topla.KOK, "urunler-kullanici.json"), {}).get("urunler", []):
    u.setdefault("marka", u["ad"].split()[0])
    urunler.append(topla.kullanici_urunu(u))
for u in urunler:
    u["boyut_kesin"] = False
cikti = {"bulunamadi": {}, "firsatlar": [], "site": {}, "online": {}}
durum = {}
topla.magaza_topla(urunler, cikti, durum, topla.oku(os.path.join(topla.KOK, "veri", "fiyatlar.json"), {}), {})
print("OZET", json.dumps(durum, ensure_ascii=False))
for uid, n in cikti["bulunamadi"].items():
    print("  yok", uid, n)
