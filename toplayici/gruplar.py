"""Fiyat kaynaklarini 4 gruba boler: 3 saatte bir tur, her turda bir grup; her kaynak gunde 2 kez okunur.

Brosurler (BIM aktuel, duydum, Tarim Kredi, akakce brosurleri, okatalog, Zirhli) ve Instagram gruba girmez,
her turda okunur. Bir grubun turu yalniz kendi kaynaklarini yeniler: digerlerinin kayitlari (fiyat, toplanma
zamani, firsat, "bulunamadi" notu) onceki dosyadan oldugu gibi tasinir; gecmise yeni olcum yazilmaz.
Tur-saat eslesmesi .github/workflows/fiyat-topla.yml icinde (GRUP). GRUP bos = butun kaynaklar.
"""

# "marketfiyati", "akakce" (adres arama, Watsons yedegi, yaklasik fiyat), "kullanici" (Ayarlar'dan eklenen
# siteler) ya da topla.MAGAZA_SITELERI kodu. Sureler 30 Ara turundan: yaklasik 22, 24, 12, 11 dk.
GRUPLAR = {
    "1": {"marketfiyati"},
    "2": {"g", "r", "w", "de", "akakce"},
    "3": {"m", "s", "o", "k"},
    "4": {"mgt", "bt", "yt", "kullanici"},
}


def grup_sec(ad, siteler):
    """Grup adi -> bu turda okunacak kaynaklar kumesi; ad bossa None (hepsi)."""
    ad = (ad or "").strip()
    if not ad:
        return None
    if ad not in GRUPLAR:
        raise SystemExit(f"Bilinmeyen GRUP: {ad!r} (gecerli: {', '.join(GRUPLAR)} ya da bos)")
    secilen = set(GRUPLAR[ad])
    # Yeni eklenen bir magaza gruplara yazilmamissa hic okunmadan kalmasin: son gruba girer
    if ad == max(GRUPLAR):
        secilen |= {k for k, s in siteler.items() if not s.get("kullanici")} - set().union(*GRUPLAR.values())
    if "kullanici" in secilen:
        secilen |= {k for k, s in siteler.items() if s.get("kullanici")}
    return secilen


def taranir(kaynak, secilen):
    return secilen is None or kaynak in secilen


def _not_kaynagi(anahtar, siteler):
    """bulunamadi / durum anahtari -> grup kaynagi; her turda okunan ya da taninmayan kaynakta None."""
    if anahtar == "marketfiyati":
        return "marketfiyati"
    if anahtar in ("w", "akakce", "akakce_watsons"):
        return "akakce"
    return next((k for k, s in siteler.items() if s["ad"].lower() == anahtar), None)


def onceki_tasi(onceki, cikti, idler, sehirler, siteler, secilen, bugun):
    """Bu turda okunmayan kaynaklarin kayitlarini onceki dosyadan cikti'ya tasir. Tasinan fiyatlar "_tasindi"
    isaretlidir: topla.isle() onlara yeni zaman damgasi vurmaz ve isareti siler."""
    if secilen is None:
        return
    okunmaz = lambda k: k is not None and k not in secilen
    if okunmaz("marketfiyati"):
        for ad in (s["ad"] for s in sehirler):
            eski = (onceki.get("sehirler") or {}).get(ad) or {}
            cikti["sehirler"][ad] = {uid: {k: dict(v, _tasindi=True) for k, v in mk.items()}
                                     for uid, mk in eski.items() if uid in idler}
            for bol in ("cesitler", "benzerler"):
                t = {uid: v for uid, v in ((onceki.get(bol) or {}).get(ad) or {}).items() if uid in idler}
                if t:
                    cikti[bol][ad] = t
        cikti["eslesmeler"] = {uid: v for uid, v in (onceki.get("eslesmeler") or {}).items() if uid in idler}
    for bol in ("site", "online"):
        for uid, mk in (onceki.get(bol) or {}).items():
            tasinan = {k: dict(v, _tasindi=True) for k, v in mk.items() if k in siteler and okunmaz(k)}
            if uid in idler and tasinan:
                cikti[bol][uid] = tasinan
    for uid, notlar in (onceki.get("bulunamadi") or {}).items():
        tasinan = {k: v for k, v in notlar.items() if okunmaz(_not_kaynagi(k, siteler))}
        if uid in idler and tasinan:
            cikti["bulunamadi"][uid] = tasinan
    alanlar = {s["alan"] for k, s in siteler.items() if okunmaz(k)}
    for f in onceki.get("firsatlar") or []:
        # "resim": akakce urun sayfasindan gelen brosur satiri (akakce brosurlerinin kendisi her turda okunur)
        bizim = f.get("kaynak") in alanlar or (f.get("kaynak") == "akakce.com" and "resim" in f and okunmaz("akakce"))
        if bizim and f.get("urun") in idler and (f.get("bitis") or bugun) >= bugun:
            cikti["firsatlar"].append(f)
    for x in onceki.get("inceleme") or []:
        kaynak = x.get("market") if x.get("sehir") in ("site", "online") else "marketfiyati"
        if x.get("urun") in idler and okunmaz(kaynak):
            cikti["inceleme"].append(x)
    if okunmaz("akakce"):
        genel = {uid: v for uid, v in ((onceki.get("yaklasik") or {}).get("genel") or {}).items() if uid in idler}
        if genel:
            cikti["yaklasik"]["genel"] = genel


def durum_tasi(onceki, durum, siteler, secilen):
    """Okunmayan kaynaklarin son durumunu da tasir: uygulamadaki saglik ekraninda kaybolmasinlar."""
    if secilen is None:
        return durum
    eski = {k: v for k, v in (onceki.get("durum") or {}).items()
            if k not in durum and _not_kaynagi(k, siteler) not in secilen | {None}}
    return {**eski, **durum}
