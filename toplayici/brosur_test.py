"""Tarim Kredi kampanyasi ve akakce brosurlerini gercek sitelerden okuyup ozetler (yalniz yazdirir, kaydetmez).
Calistirma: Kesif is akisi, siteler=brosur"""
import json, os
from datetime import datetime
import topla

simdi = datetime.now(topla.TR)
cikti = {"firsatlar": [], "yaklasan": [], "sehirler": {}, "site": {}, "online": {}}
durum = {}
urunler = topla.oku(os.path.join(topla.KOK, "urunler.json"), {}).get("urunler", [])
urunler += [topla.kullanici_urunu(u) for u in topla.oku(os.path.join(topla.KOK, "urunler-kullanici.json"), {}).get("urunler", [])]
for u in urunler:
    u["boyut_kesin"] = False
sehirler = topla.oku(os.path.join(topla.KOK, "sehirler.json"), {}).get("sehirler", [])
ekler = topla.brosur_siteleri_topla(urunler, cikti, durum, sehirler, simdi, simdi.strftime("%Y-%m-%dT%H:%M"))
for kaynak, liste in ekler.items():
    for k in liste or []:
        print(kaynak, k["magaza"], k["baslik"], k["bas"], k["bit"], len(k["urunler"]), "ürün, örnek:", json.dumps(k["urunler"][:2], ensure_ascii=False))
print("miktarı ürün sayfasından:", [(o["urun"], o["miktar"]) for k in ekler.get("tkkoop.com.tr") or [] for o in k["urunler"] if "," in o["miktar"]])
for f in cikti["firsatlar"] + cikti["yaklasan"]:
    print("eşleşme", f["urun"], f["market"], f["baslik"], f["firsat_fiyati"], f["kosul"])
print(json.dumps(durum, ensure_ascii=False))
