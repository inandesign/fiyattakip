"""Aktif katalog dosyasi (uygulamadaki "Kataloglar" sekmesi icin).

Her turda yalniz su an gecerli (ya da yakinda baslayacak) brosur/aktuel/paylasim urunlerini
veri/katalog-aktif.json'a yazar:
  - okatalog.com brosurleri ve marketin kendi sitesindeki kataloglar (veri/katalog.json, sehre gore)
  - BIM aktuel urunleri (fiyatlar.json bim_aktuel; BIM sitesi okunamazsa onceki turdakiler korunur)
  - Instagram paylasimlarindan okunan firsatlar (veri/sosyal.json)
  - Tarim Kredi kampanya sayfasi ve akakce brosurleri (topla.py brosur_siteleri_topla; "ekler")
Suresi biten ya da kaynaktan kalkan katalog bu dosyadan silinir, ama fiyat gecmisi kaybolmasin diye
once veri/katalog-arsiv/YYYY-MM.json'a (bittigi aya gore) tasinir. Arsiv dosyalari ay bitince degismez.
"""
import json, os, re
from datetime import datetime, timedelta

SURUM = 1
ALANLAR = ("kod", "magaza", "baslik", "bas", "bit", "sayfa", "pdf", "okundu")
URUN_ALANLARI = ("marka", "urun", "miktar", "fiyat", "eski_fiyat", "kosul", "sayfa", "url", "cesit", "adet", "kategori", "aciklama")  # sayfa: brosur sayfa no, url: urun sayfasi
BIM_GUN = 7  # tek gunluk BIM aktueli (bitis yazmaz, "stoklarla sinirli") bu kadar gun aktif sayilir


MIKTAR_RE = re.compile(r"^~?\s*\d+([.,]\d+)?\s*(x\s*\d+([.,]\d+)?\s*)?(g|gr|kg|mg|ml|cl|l|lt|litre|adet|li|lı|lu|lü|'li|'lı|cm|yaprak|tablet|kapsül)?\.?$", re.I)


def marka_duzelt(o):
    """Kaynak sayfada marka ile gramaj yer degistirmisse (BIM: marka '130 G', miktar 'Tommis') duzeltir."""
    marka, miktar = (o.get("marka") or "").strip(), (o.get("miktar") or "").strip()
    if marka and MIKTAR_RE.match(marka):
        if miktar and not MIKTAR_RE.match(miktar):
            o["marka"], o["miktar"] = miktar, marka
        else:
            o["marka"], o["miktar"] = "", miktar or marka
    return o


def _urunler(liste):
    out = []
    for o in liste or []:
        if not isinstance(o, dict) or not (o.get("fiyat") or 0) > 0 or not (o.get("urun") or o.get("marka")):
            continue
        o = marka_duzelt(dict(o))
        if not isinstance(o.get("sayfa"), int) or o["sayfa"] <= 0:
            o.pop("sayfa", None)
        if not str(o.get("url") or "").startswith("https://"):
            o.pop("url", None)
        out.append({k: o[k] for k in URUN_ALANLARI if o.get(k) not in (None, "")})
    return out


def _kayit(anahtar, kaynak, sehir, v, ek=None):
    k = {"id": anahtar, "kaynak": kaynak, "sehir": sehir}
    k.update({a: v.get(a) for a in ALANLAR if v.get(a) not in (None, "")})
    k.update(ek or {})
    k["urunler"] = _urunler(v.get("urunler"))
    return k


def _gecerli(k, bugun):
    return bool(k.get("kod") and k["urunler"] and (not k.get("bit") or k["bit"] >= bugun))


def _kelimeler(o):
    t = f"{o.get('marka') or ''} {o.get('urun') or ''}".replace("İ", "i").replace("I", "ı").lower()
    return {w for w in re.findall(r"\w{3,}", t) if w not in ("çeşitleri", "çeşit")}


def tekrarlari_at(kataloglar, kod, asil):
    """Ayni kampanya hem marketin kendi sitesinden (asil) hem brosur resminden okunduysa, resimden gelen
    kopya urunler (ayni fiyat + adin en az yarisi ayni) atilir; yalniz brosurde olanlar kalir."""
    site = [(o["fiyat"], _kelimeler(o)) for k in kataloglar if k["kaynak"] == asil for o in k["urunler"]]
    if not site:
        return
    for k in kataloglar:
        if k.get("kod") == kod and k["kaynak"] == "okatalog.com":
            k["urunler"] = [o for o in k["urunler"] if not any(
                abs(f - o["fiyat"]) < 0.01 and 2 * len(_kelimeler(o) & w) >= len(_kelimeler(o)) for f, w in site)]


def akakce_tekrarlari_at(kataloglar, bugun):
    """akakce ayni brosurleri yeniden yayimliyor: baska kaynakta (okatalog, Instagram, kendi sitesi) ya da baska bir
    akakce brosurunde o gun de gecerli ayni fiyatli, adi uyan urun varsa akakce kopyasi atilir."""
    def benzer(a, b):
        return bool(a and b) and 2 * len(a & b) >= min(len(a), len(b))
    var = {}
    for k in kataloglar:
        if k["kaynak"] != "akakce.com" and _gecerli(k, bugun):
            var.setdefault(k["kod"], []).append((k.get("sehir"), k.get("bas") or "", [(o["fiyat"], _kelimeler(o)) for o in k["urunler"]]))
    for k in sorted((k for k in kataloglar if k["kaynak"] == "akakce.com" and _gecerli(k, bugun)), key=lambda k: -len(k["urunler"])):
        basla = max(k.get("bas") or "", bugun)
        diger = [x for s, bas, l in var.get(k["kod"], []) if s in (None, k.get("sehir")) and bas <= basla for x in l]
        k["urunler"] = [o for o in k["urunler"] if not any(abs(f - o["fiyat"]) < 0.01 and benzer(_kelimeler(o), w) for f, w in diger)]
        var.setdefault(k["kod"], []).append((k.get("sehir"), k.get("bas") or "", [(o["fiyat"], _kelimeler(o)) for o in k["urunler"]]))


def aktif_kataloglar(katalog_onb, bim_aktuel, sosyal_onb, hesaplar, bugun, onceki=None, ekler=None):
    """Aktif katalog listesini dondurur. onceki: bir onceki katalog-aktif.json (BIM okunamazsa korunur).
    ekler: {kaynak: [katalog kayitlari]}; bir kaynak None ise bu tur okunamadi, onceki kayitlari korunur."""
    out = []
    for sehir, onb in (katalog_onb or {}).items():
        for pid, v in onb.items():
            out.append(_kayit(pid if v.get("kaynak") else f"okatalog:{pid}", v.get("kaynak") or "okatalog.com", sehir, v))
    if bim_aktuel:
        for v in bim_aktuel:
            anahtar = (v.get("sayfa") or "").rsplit("=", 1)[-1] or v.get("baslik", "")
            ek = {}
            if not v.get("bit") and v.get("bas"):
                ek = {"bit": (datetime.strptime(v["bas"], "%Y-%m-%d") + timedelta(days=BIM_GUN)).strftime("%Y-%m-%d"),
                      "bitis_tahmini": True}
            out.append(_kayit(f"bim:{anahtar}", "bim.com.tr", None, v, ek))
    else:  # BIM sitesi bu tur okunamadi: onceki turun hala gecerli BIM kayitlarini koru
        out += [k for k in (onceki or {}).get("kataloglar", []) if k.get("kaynak") == "bim.com.tr"]
    yerel = {h.get("instagram"): h.get("sehir") for h in hesaplar or [] if h.get("instagram")}
    for pid, v in (sosyal_onb or {}).items():
        ek = {"hesap": v.get("hesap"), "bitis_tahmini": True} if v.get("bitis_tahmini") else {"hesap": v.get("hesap")}
        out.append(_kayit(f"instagram:{pid}", "instagram.com", yerel.get(v.get("hesap")), v, ek))
    for kaynak, liste in (ekler or {}).items():
        if liste is None:
            out += [k for k in (onceki or {}).get("kataloglar", []) if k.get("kaynak") == kaynak]
        else:
            out += [_kayit(v["id"], kaynak, v.get("sehir"), v) for v in liste]
    tekrarlari_at(out, "t", "tkkoop.com.tr")
    akakce_tekrarlari_at(out, bugun)
    out = [k for k in out if _gecerli(k, bugun)]
    out.sort(key=lambda k: (k.get("sehir") or "", k.get("bit") or "9999", k.get("magaza") or "", k["id"]))
    return out


def aktif_yaz(kok, katalog_onb, bim_aktuel, sosyal_onb, hesaplar, bugun, zaman, ekler=None):
    """veri/katalog-aktif.json'u yazar; aktiften dusen kataloglari aylik arsive tasir. (aktif, arsive_giden) sayisi."""
    yol = os.path.join(kok, "veri", "katalog-aktif.json")
    try:
        with open(yol, encoding="utf-8") as f:
            onceki = json.load(f)
    except (OSError, ValueError):
        onceki = {}
    aktif = aktif_kataloglar(katalog_onb, bim_aktuel, sosyal_onb, hesaplar, bugun, onceki, ekler)
    simdiki = {k["id"] for k in aktif}
    dusen = [k for k in onceki.get("kataloglar", []) if k.get("id") not in simdiki]
    aylar = {}
    for k in dusen:
        ay = (k.get("bit") if k.get("bit") and k["bit"] < bugun else bugun)[:7]
        aylar.setdefault(ay, []).append(dict(k, arsivlendi=zaman))
    for ay, liste in aylar.items():
        ayol = os.path.join(kok, "veri", "katalog-arsiv", f"{ay}.json")
        try:
            with open(ayol, encoding="utf-8") as f:
                arsiv = json.load(f)
        except (OSError, ValueError):
            arsiv = {"_aciklama": "Suresi biten katalog/brosur/paylasim urunleri (fiyat gecmisi icin).", "kataloglar": {}}
        for k in liste:
            arsiv["kataloglar"][k["id"]] = k
        _yaz(ayol, arsiv)
    _yaz(yol, {"surum": SURUM, "guncelleme": zaman, "bugun": bugun,
               "_aciklama": "Yalniz su an gecerli ve yakinda baslayacak katalog urunleri. sehir bos = tum sehirler. "
                            "Bitenler veri/katalog-arsiv/ altinda.",
               "urun_sayisi": sum(len(k["urunler"]) for k in aktif), "kataloglar": aktif})
    return len(aktif), len(dusen)


def _yaz(yol, veri):
    os.makedirs(os.path.dirname(yol), exist_ok=True)
    gecici = yol + ".tmp"
    with open(gecici, "w", encoding="utf-8") as f:
        json.dump(veri, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(gecici, yol)
