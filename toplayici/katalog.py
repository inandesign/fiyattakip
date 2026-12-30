"""okatalog.com sehir sayfasindaki market brosurlerini okur.

Brosurler taranmis resim PDF'idir (metin yok). Her yeni PDF bir kez Gemini'ye
gonderilir; okunan urun+fiyat listesi veri/katalog.json'da saklanir. Suresi gecen
kataloglar silinir. Anahtar (GEMINI_API_KEY) GitHub Secrets'tan gelir; yoksa bu
kaynak atlanir. Okunan fiyatlar "katalog resminden yapay zeka ile okundu" etiketiyle
firsat olarak yazilir, kullanici brosurden dogrulayabilsin diye sayfa adresi eklenir.
"""
import base64, html as htmlmod, io, json, os, re, time, urllib.request, urllib.error
from datetime import datetime

OKATALOG = "https://www.okatalog.com"
UA = "AkilliSepetFiyat/1.0 (kisisel kullanim; brosur okuma)"
GEMINI_ADRES = "https://generativelanguage.googleapis.com/v1beta/models/"
MODELLER = [m for m in [os.environ.get("GEMINI_MODEL", "")] if m] + ["gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]
# Ucretsiz kotalar proje basina ve gunluk (3.8/3.6 flash cok dusuk, flash-lite genis). 3.8 sona birakilir: uygulamadaki
# fotograf/fis okuma once onu kullaniyor. Gunluk kotasi biten model bu turda bir daha denenmez.
KOTASI_BITEN = set()
EN_COK_YENI = int(os.environ.get("KATALOG_EN_COK", "8"))  # bir turda okunacak en fazla yeni PDF (gunde 8 tur)
EN_BUYUK_PDF = 18 * 1024 * 1024
DILIM = 12  # uzun brosur Gemini'ye bu kadar sayfalik parcalarla gonderilir
BROSUR_DAKIKA = 12  # bir brosure bir turda ayrilan en fazla sure; kalan sayfalar sonraki turda okunur

# okatalog magaza adi (sayfa adresindeki) -> uygulamadaki market kodu
SLUG_KODU = {"a101": "a", "bim": "b", "sok": "s", "migros": "m", "carrefoursa": "c", "carrefoursa-super": "c",
             "tarim-kredi-market": "t", "hakmar": "k", "hakmar-express": "k", "halkmar": "h", "duzpas-hipermarket": "d",
             "yunus-market": "y", "file-market": "f", "bizim-toptan": "bt", "makbul": "mb", "zirhli-toptan": "zg",
             "zirhli-gross": "zg", "sec-market": "sc", "gratis": "g", "watsons": "w", "rossmann": "r",
             "anil-hipermarket": "n", "ozdilek": "o", "eve-kozmetik": "ev"}

TALIMAT = """Bu bir Türk market broşürü (indirim kataloğu). Broşürdeki HER ürünü fiyatıyla birlikte çıkar.
Yalnız JSON dizi döndür. Her öğe:
{"marka": "...", "urun": "marka hariç ürün adı ve çeşidi", "miktar": "500 ml / 1 kg / 3x100 g / 12 adet gibi, yoksa boş",
 "fiyat": sayı (TL, broşürde yazan satış fiyatı), "eski_fiyat": sayı ya da null (üstü çizili/önceki fiyat varsa),
 "kosul": "kart ile, 2 al 1 öde, kg fiyatı gibi koşul varsa kısa yazı, yoksa boş", "sayfa": sayfa numarası,
 "cesit": "aroma/renk/tür gibi çeşit (ör. çilekli, beyaz, light), yoksa boş", "adet": paketteki adet sayısı (ör. 3x100 g -> 3, 12'li -> 12) ya da null,
 "kategori": "Gıda | İçecek | Temizlik | Kişisel bakım | Kozmetik | Bebek | Ev ve mutfak | Giyim | Elektronik | Diğer",
 "aciklama": "broşürde yazan kısa ek bilgi (ör. dondurulmuş, yerli üretim, %20 fazla, garantili), en çok 60 harf, yoksa boş"}
Kurallar: Fiyatı okunamayan ya da emin olmadığın ürünü YAZMA. Kuruşları doğru oku (ör. 129,50 -> 129.5).
Tahmin yürütme, broşürde yazmayan bilgiyi ekleme."""


def _al(url, kabul="*/*", ikili=False, zaman_asimi=40):
    r = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": kabul, "Accept-Language": "tr-TR,tr;q=0.9"})
    with urllib.request.urlopen(r, timeout=zaman_asimi) as y:
        b = y.read(EN_BUYUK_PDF + 1)
    return b if ikili else b.decode("utf-8", "replace")


def _tarih(s):
    try:
        return datetime.strptime(s, "%d.%m.%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def katalog_listesi(sehir_slug):
    """Sehir sayfasindaki brosur kartlari: [{id, pdf, magaza, slug, kod, baslik, bas, bit, sayfa}]"""
    h = _al(f"{OKATALOG}/{sehir_slug}", "text/html")
    sonuc, gor = [], set()
    parcalar = re.split(r'(?=<div class="shadow-md text-center)', h)
    for p in parcalar:
        m_pdf = re.search(r'id="df_(\d+)"\s+source="([^"]+?\.pdf)"', p)
        m_mag = re.search(r'href="/' + re.escape(sehir_slug) + r'/katalog-brosur/([a-z0-9-]+)"[^>]*>\s*([^<]+?)\s*</a>', p)
        m_tar = re.search(r'(\d{2}\.\d{2}\.\d{4})\s*-\s*(\d{2}\.\d{2}\.\d{4})', p)
        if not (m_pdf and m_mag) or m_pdf.group(1) in gor:
            continue
        gor.add(m_pdf.group(1))
        m_bas = re.search(r'<p class="font-bold[^"]*">\s*([^<]+?)\s*</p>', p)
        slug = m_mag.group(1)
        sonuc.append({"id": m_pdf.group(1), "pdf": OKATALOG + m_pdf.group(2).replace("\\", "/"),
                      "magaza": htmlmod.unescape(m_mag.group(2)), "slug": slug, "kod": SLUG_KODU.get(slug),
                      "baslik": htmlmod.unescape(m_bas.group(1)) if m_bas else "",
                      "bas": _tarih(m_tar.group(1)) if m_tar else None, "bit": _tarih(m_tar.group(2)) if m_tar else None,
                      "sayfa": f"{OKATALOG}/{sehir_slug}/katalog-brosur/{slug}"})
    return sonuc


def _sayi(x):
    if isinstance(x, (int, float)):
        return float(x) if x > 0 else None
    if isinstance(x, str):
        s = x.replace("TL", "").replace("₺", "").strip()
        if re.fullmatch(r"\d{1,3}(\.\d{3})*(,\d{1,2})?", s):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", ".")
        try:
            v = float(s)
            return v if v > 0 else None
        except ValueError:
            return None
    return None


KATEGORILER = ("Gıda", "İçecek", "Temizlik", "Kişisel bakım", "Kozmetik", "Bebek", "Ev ve mutfak", "Giyim", "Elektronik", "Diğer")


def urun_ekleri(o):
    """Gemini'nin okudugu ek ayrintilar (cesit, adet, kategori, aciklama); bos/gecersiz olanlar yazilmaz."""
    ek = {}
    cesit = str(o.get("cesit") or "").strip()[:40]
    if cesit:
        ek["cesit"] = cesit
    try:
        adet = int(float(str(o.get("adet") or 0).replace(",", ".")))
    except ValueError:
        adet = 0
    if 1 < adet <= 500:
        ek["adet"] = adet
    kucuk = lambda t: t.replace("İ", "i").replace("I", "ı").lower().strip()
    kat = kucuk(str(o.get("kategori") or ""))
    kat = next((k for k in KATEGORILER if kucuk(k) == kat or kucuk(k).split()[0] == kat.split()[0]), None) if kat else None
    if kat:
        ek["kategori"] = kat
    aciklama = str(o.get("aciklama") or "").strip()[:60]
    if aciklama:
        ek["aciklama"] = aciklama
    return ek


GEMINI_SAYAC = {"cagri": 0}  # bu turda yapilan Gemini istegi (uygulamadaki saglik ekrani icin)
SON_OKUMA = {"yarim": False}  # son Gemini cevabi yarida kesildi mi (yalniz yarim_olur=True iken)
SON_NESNE = {}  # son Gemini cevabi nesneyse (or. gecerlilik tarihleri) burada kalir


class GeciciHata(RuntimeError):
    """Gemini tum modellerde gecici yogunluk/kota (503/429) dondurdu; kayit sonraki turda yeniden denenir."""


GECICI_KODLAR = (429, 500, 503)


def _tam_nesneler(metin):
    """Yarida kesilmis ya da bir yeri bozuk JSON dizisinden saglam {...} ogelerini cikarir."""
    out = []
    for parca in re.findall(r"\{[^{}]*\}", metin):
        try:
            out.append(json.loads(parca))
        except ValueError:
            continue
    return out


def kota_adlari(hata):
    """429 cevabindaki asilan kotalar: 'GenerateRequestsPerDay...-FreeTier=20' (gunluk mu dakikalik mi anlasilsin)."""
    return ", ".join(f"{v.get('quotaId')}={v.get('quotaValue')}" for d in hata.get("details") or []
                     for v in d.get("violations") or [] if v.get("quotaId"))


def gemini_oku(pdf_bayt, anahtar, mime="application/pdf", talimat=None, ekler=(), zaman_asimi=180, deneme_sayisi=2,
               yarim_olur=False, ilk_model=None):
    """ekler: ek dosyalar [(mime, bayt)] (or. bir paylasimin diger resimleri)
    yarim_olur: cevap yarida kesilirse saglam ogeler dondurulur ve SON_OKUMA["yarim"] True olur.
    ilk_model: once bu model denenir (uzun brosurde az once cevap veren model)."""
    parcalar = [{"inline_data": {"mime_type": mime, "data": base64.b64encode(pdf_bayt).decode()}}]
    parcalar += [{"inline_data": {"mime_type": m, "data": base64.b64encode(b).decode()}} for m, b in ekler]
    govde = json.dumps({
        "contents": [{"role": "user", "parts": parcalar + [{"text": talimat or TALIMAT}]}],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }).encode()
    son, gecici = None, True
    for model in sorted(MODELLER, key=lambda m: m != ilk_model):
        if model in KOTASI_BITEN:
            son = son or f"{model}: gunluk kota doldu"
            continue
        for deneme in range(deneme_sayisi):
            try:
                GEMINI_SAYAC["cagri"] += 1
                r = urllib.request.Request(GEMINI_ADRES + model + ":generateContent", data=govde, headers={
                    "Content-Type": "application/json", "x-goog-api-key": anahtar})
                with urllib.request.urlopen(r, timeout=zaman_asimi) as y:
                    cevap = json.loads(y.read().decode("utf-8"))
                metin = "".join(p.get("text", "") for p in cevap["candidates"][0]["content"]["parts"])
                metin = re.sub(r"^```(?:json)?|```$", "", metin.strip()).strip()
                SON_OKUMA["yarim"] = False
                try:
                    liste = json.loads(metin)
                except ValueError:
                    liste = _tam_nesneler(metin) if yarim_olur else []
                    if not liste:
                        raise
                    SON_OKUMA["yarim"] = True
                global SON_NESNE
                SON_NESNE = liste if isinstance(liste, dict) else {}
                if isinstance(liste, dict):
                    liste = next((v for v in liste.values() if isinstance(v, list)), [])
                urunler = []
                for o in liste if isinstance(liste, list) else []:
                    if not isinstance(o, dict):
                        continue
                    f = _sayi(o.get("fiyat"))
                    ad = " ".join(str(o.get(k) or "") for k in ("urun",)).strip()
                    if not f or not ad or f > 100000:
                        continue
                    e = _sayi(o.get("eski_fiyat"))
                    ek = urun_ekleri(o)
                    urunler.append({"marka": str(o.get("marka") or "").strip()[:60], "urun": ad[:160],
                                    "miktar": str(o.get("miktar") or "").strip()[:40], "fiyat": round(f, 2),
                                    "eski_fiyat": round(e, 2) if e and e > f else None,
                                    "kosul": str(o.get("kosul") or "").strip()[:80], "sayfa": o.get("sayfa"), **ek})
                return urunler, model
            except urllib.error.HTTPError as e:
                try:
                    hata = json.loads(e.read().decode("utf-8", "replace")).get("error", {})
                    neden = hata.get("message", "")[:160]
                except Exception:
                    hata, neden = {}, ""
                kota = kota_adlari(hata) if e.code == 429 else ""
                son = f"{model}: HTTP {e.code} {kota or neden}"
                if e.code not in GECICI_KODLAR and e.code != 404:
                    gecici = False
                if e.code in (400, 404):
                    break  # bu model yok/desteklemiyor: siradakine gec
                print(f"  {son}", flush=True)
                if "PerDay" in kota:
                    KOTASI_BITEN.add(model)
                    break
                time.sleep(20 * (deneme + 1))
            except Exception as e:  # zaman asimi, bozuk JSON
                son = f"{model}: {type(e).__name__} {str(e)[:120]}"
                gecici = False
                print(f"  {son}", flush=True)
                time.sleep(5)
    if gecici and son:
        raise GeciciHata(f"Gemini şu an yoğun (geçici, Google kaynaklı); bir sonraki turda yeniden denenecek. [{son[:90]}]")
    raise RuntimeError(son)


def _sayfa(o):
    return o["sayfa"] if isinstance(o.get("sayfa"), int) else 0


def _pdf_dilimi(pdf, bas):
    """PDF'in bas. sayfasindan baslayan en cok DILIM sayfalik parcasi: (bayt, parcadaki sayfa, toplam sayfa).
    pypdf yoksa ya da PDF bolunemiyorsa None (brosur tek seferde okunur)."""
    try:
        from pypdf import PdfReader, PdfWriter
        okur = PdfReader(io.BytesIO(pdf))
        toplam = len(okur.pages)
        if bas == 1 and toplam <= DILIM:
            return pdf, toplam, toplam
        yazar = PdfWriter()
        for s in okur.pages[bas - 1:bas - 1 + DILIM]:
            yazar.add_page(s)
        cikti = io.BytesIO()
        yazar.write(cikti)
        return cikti.getvalue(), len(yazar.pages), toplam
    except Exception as e:
        print(f"  PDF bolunemedi, tek seferde okunacak: {type(e).__name__} {str(e)[:80]}", flush=True)
        return None


def brosur_oku(pdf, anahtar, onceki=(), bas=1):
    """Brosurun tamamini okur: (urunler, model, kalan). Uzun brosur tek istekte okutulunca Gemini sayfa atliyor ya da
    cevap yarida kesiliyor; bu yuzden DILIM sayfalik parcalar halinde okunur. kalan: okunamayan ilk sayfa ya da None
    (sonraki tur oradan surer). onceki/bas: daha once okunan urunler ve devam edilecek sayfa."""
    urunler, model, basladi = list(onceki), None, time.time()
    while True:
        if time.time() - basladi > BROSUR_DAKIKA * 60:
            return urunler, model, bas
        t0 = time.time()
        dilim = _pdf_dilimi(pdf, bas)
        if dilim is None:
            urunler, model = gemini_oku(pdf, anahtar, yarim_olur=True)
            return urunler, model, None
        parca, adet, toplam = dilim
        try:
            yeni, model = gemini_oku(parca, anahtar, yarim_olur=True, ilk_model=model)
        except RuntimeError as e:
            if not urunler:
                raise
            print(f"  {bas}. sayfadan sonrasi okunamadi: {e}", flush=True)
            return urunler, model, bas
        print(f"  sayfa {bas}-{bas + adet - 1}/{toplam}: {len(yeni)} urun, {time.time() - t0:.0f} sn [{model}]", flush=True)
        for o in yeni:  # parcadaki sayfa no -> brosurdeki sayfa no (basili numara yazildiysa zaten dogrudur)
            n = _sayfa(o)
            o["sayfa"] = n + bas - 1 if 1 <= n <= adet else n if bas <= n < bas + adet else None
        son = max(map(_sayfa, yeni), default=0)
        if SON_OKUMA["yarim"] and son > bas:  # son sayfa eksik kalmis olabilir: o sayfadan devam edilir
            urunler += [o for o in yeni if _sayfa(o) < son]
            bas = son
            continue
        urunler += yeni
        bas += adet
        if bas > toplam:
            return urunler, model, None
        time.sleep(4)


def katalog_guncelle(onbellek, sehir_slug, bugun, durum):
    """onbellek: veri/katalog.json icerigi (pdf id -> kayit). Yeni PDF'leri okur, sureleri gecenleri siler."""
    anahtar = os.environ.get("GEMINI_API_KEY", "").strip().strip('"').strip("'").strip()
    for k in [k for k, v in onbellek.items() if v.get("bit") and v["bit"] < bugun]:
        del onbellek[k]
    try:
        liste = katalog_listesi(sehir_slug)
    except Exception as e:
        durum["hata"] += 1
        durum["hatalar"].append(f"liste: {e}"[:200])
        return
    print(f"okatalog {sehir_slug}: {len(liste)} brosur", flush=True)
    if not liste:  # sehir sayfasinda her zaman onlarca brosur var: bos liste sayfa yapisinin degistigini gosterir
        durum["hata"] += 1
        durum["hatalar"].append("liste bos geldi: okatalog sayfa yapisi degismis olabilir")
    if not anahtar:
        durum["hatalar"].append("GEMINI_API_KEY yok: brosurler okunmadi")
    yeni, tekrar = 0, []
    for k in liste:
        if k["bit"] and k["bit"] < bugun:
            continue
        # Marketin kendi sitesindeki ayni katalog zaten okunduysa kopyasi okunmaz (bkz. market_kataloglari.py)
        if any(v.get("kaynak") and v.get("urunler") and (v["kod"], v["bas"], v["bit"]) == (k["kod"], k["bas"], k["bit"])
               for v in onbellek.values()):
            onbellek.pop(k["id"], None)
            continue
        kayit = onbellek.get(k["id"])
        if kayit and kayit.get("urunler") is not None and not kayit.get("kalan"):
            kayit.update({x: k[x] for x in ("magaza", "kod", "baslik", "bas", "bit", "sayfa", "pdf")})
            durum["basarili"] += 1  # daha once okunmus, hala yayinda: yeni brosur cikmayan tur basarisiz sayilmasin
            continue
        if not kayit:  # okunamasa da listede bagliantisiyla gorunsun
            onbellek[k["id"]] = dict(k, urunler=None)
        if not anahtar or yeni >= EN_COK_YENI:
            continue
        yeni += 1
        if not _oku_kaydet(onbellek, k, anahtar, durum, son_deneme=False):
            tekrar.append(k)
        time.sleep(4)
    # Gemini yogunluk (503) yuzunden okunamayanlar: biraz bekleyip turun sonunda bir kez daha
    if tekrar:
        print(f"  {len(tekrar)} brosur Gemini yogunlugu nedeniyle 90 sn sonra yeniden denenecek", flush=True)
        time.sleep(90)
        for k in tekrar:
            _oku_kaydet(onbellek, k, anahtar, durum, son_deneme=True)
            time.sleep(4)


def _oku_kaydet(onbellek, k, anahtar, durum, son_deneme):
    """Brosuru okur ve onbellege yazar. Gecici Gemini hatasinda ilk denemede False dondurur (hata sayilmaz)."""
    try:
        pdf = _al(k["pdf"], "application/pdf", ikili=True, zaman_asimi=90)
        if len(pdf) > EN_BUYUK_PDF or not pdf.startswith(b"%PDF"):
            raise RuntimeError(f"PDF degil ya da cok buyuk ({len(pdf)} bayt)")
        eski = onbellek.get(k["id"]) or {}
        eski = eski if eski.get("kalan") and eski.get("pdf") == k["pdf"] else {}  # yarim kalan okuma surdurulur
        urunler, model, kalan = brosur_oku(pdf, anahtar, eski.get("urunler") or (), eski.get("kalan") or 1)
        onbellek[k["id"]] = dict(k, urunler=urunler, model=model or eski.get("model"),
                                 okundu=datetime.now().strftime("%Y-%m-%dT%H:%M"), **({"kalan": kalan} if kalan else {}))
        durum["basarili"] += 1
        if kalan:
            durum["hatalar"].append(f"{k['magaza']} {k['id']}: {kalan}. sayfadan sonrası bir sonraki turda okunacak")
        print(f"  {k['magaza']} {k['baslik']} ({k['bas']}-{k['bit']}): {len(urunler)} urun okundu [{model}]", flush=True)
    except GeciciHata as e:
        if not son_deneme:
            return False
        durum["hata"] += 1
        durum["hatalar"].append(f"{k['magaza']} {k['id']}: {e}"[:200])
        print(f"  {k['magaza']} {k['id']} okunamadi: {e}", flush=True)
    except Exception as e:
        durum["hata"] += 1
        durum["hatalar"].append(f"{k['magaza']} {k['id']}: {e}"[:200])
        print(f"  {k['magaza']} {k['id']} okunamadi: {e}", flush=True)
    return True


KART_RE = re.compile(r"kart|üye|uye|gold|platinum|club|money|clubcard|program", re.I)


def katalog_firsatlari(onbellek, urunler, puanla, birim_fiyat, bugun, zaman, normal_fiyat,
                       kaynak="okatalog.com", etiket="Broşür fiyatı",
                       dogrulama="broşür resminden yapay zekâ ile okundu, broşürden kontrol et", yaklasan=None):
    """Okunan brosur urunlerini takip edilen urunlerle eslestirir; firsat kayitlari dondurur.
    normal_fiyat(uid, kod) -> o marketin bilinen normal fiyati ya da None.
    yaklasan listesi verilirse henuz baslamamis (tarihli) brosurlerin kayitlari oraya eklenir;
    bunlar gecerli firsat sayilmaz, uygulama "su tarihte su fiyat" diye gosterir."""
    cikti = []
    for k in onbellek.values():
        gelecek = bool(k.get("bas") and k["bas"] > bugun)
        if not k.get("kod") or not k.get("urunler") or (gelecek and (yaklasan is None or not k.get("bit"))):
            continue
        for u in urunler:
            en_iyi = None
            for o in k["urunler"]:
                baslik = " ".join(str(o.get(a) or "").strip() for a in ("marka", "urun", "miktar")).strip()
                p = puanla(u, baslik, o.get("marka") or "")
                if not p or p[0] < 0.5:
                    continue
                if en_iyi is None or (p[0], -p[1]) > (en_iyi[0][0], -en_iyi[0][1]):
                    en_iyi = (p, o, baslik)
            if not en_iyi:
                continue
            p, o, baslik = en_iyi
            fiyat = o["fiyat"]
            olcekli = birim_fiyat(u, p, fiyat)  # farkli boyutsa bizim boyuta olcekli fiyat
            oran = (olcekli / fiyat) if olcekli else 1
            n = (o["eski_fiyat"] * oran) if o.get("eski_fiyat") else normal_fiyat(u["id"], k["kod"])
            n = round(n, 2) if n else None
            kosul = etiket + (f" ({k['bas'][8:10]}.{k['bas'][5:7]}–{k['bit'][8:10]}.{k['bit'][5:7]})" if k.get("bas") and k.get("bit") else "")
            if o.get("kosul"):
                kosul += f", {o['kosul']}"
            if k.get("bit") and k["bit"] < bugun:
                continue
            if p[1]:
                kosul += f", ilandaki paket: {o.get('miktar') or 'farklı boyut'} = {fiyat:.2f} TL"
            hedef = olcekli or fiyat
            (yaklasan if gelecek else cikti).append({"urun": u["id"], "market": k["kod"], "kaynak": k.get("kaynak") or kaynak, "url": k["sayfa"], "pdf": k["pdf"],
                          "baslik": baslik, "normal_fiyat": n if n and n > hedef else None, "firsat_fiyati": round(hedef, 2),
                          "paket_fiyati": fiyat if p[1] else None, "farkli_boyut": bool(p[1]),
                          "indirim_yuzde": round((1 - hedef / n) * 100) if n and n > hedef else None,
                          "tur": "kart" if KART_RE.search(o.get("kosul") or "") else "katalog", "kosul": kosul, "toplandi": zaman, "baslangic": k.get("bas"), "bitis": k.get("bit"),
                          "katalog": f"{k['magaza']} {k.get('baslik', '')}".strip(),
                          "dogrulama": dogrulama})
    return cikti
