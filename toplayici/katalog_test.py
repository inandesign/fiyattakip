"""Zirhli Gross'un kendi kataloglarini gercek siteden okuyup ozetler (yalniz yazdirir, kaydetmez).
Calistirma: Kesif is akisi, siteler=zirhli"""
import collections, json, os
from datetime import datetime
import katalog, market_kataloglari, topla

bugun = datetime.now(topla.TR).strftime("%Y-%m-%d")
onb, durum = {}, {"basarili": 0, "bulunamadi": 0, "hata": 0, "hatalar": []}
market_kataloglari.zirhli_guncelle(onb, bugun, durum)
for v in onb.values():
    urunler = v.pop("urunler") or []
    print(json.dumps(v, ensure_ascii=False), len(urunler), "ürün")
    print("sayfa başına:", sorted(collections.Counter(katalog._sayfa(o) for o in urunler).items()))
    for o in urunler[:: max(1, len(urunler) // 25)]:
        print("  ", o.get("sayfa"), o["marka"], "|", o["urun"], "|", o["miktar"], "|", o["fiyat"], o["eski_fiyat"] or "", o["kosul"])
print(json.dumps(durum, ensure_ascii=False), "Gemini isteği:", katalog.GEMINI_SAYAC["cagri"])
