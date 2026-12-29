"""Instagram (Meta API) ayarlarini dener; anahtari asla yazdirmaz."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sosyal
a = os.environ.get("IG_ERISIM_ANAHTARI", "").strip()
h = os.environ.get("IG_HESAP_ID", "").strip()
print("anahtar uzunluk", len(a), "| hesap id", (h[:4] + "...") if h else "YOK", "(1784 ile baslamali)" if h and not h.startswith("1784") else "")
try:
    izin = sosyal._graph("me/permissions", {}, a).get("data") or []
    print("izinler:", ", ".join(f"{i.get('permission')}={i.get('status')}" for i in izin))
except Exception as e:
    print("izinler HATA", e)
try:
    print("kendi hesap:", sosyal._graph(h, {"fields": "username,name"}, a))
except Exception as e:
    print("kendi hesap HATA", e)
# "instagram:ad1,ad2" verilirse yalniz bu aday hesaplar denenir (hesap adi dogrulamak icin)
adaylar = [x.strip().lstrip("@") for x in os.environ.get("IG_GIRDI", "").partition(":")[2].split(",") if x.strip()]
for k in adaylar:
    try:
        v = sosyal._graph(h, {"fields": f"business_discovery.username({k}){{username,name,followers_count,media_count,biography,website}}"}, a)
        b = v.get("business_discovery") or {}
        print("ADAY @" + k, "VAR |", b.get("name"), "| takipci", b.get("followers_count"), "| gonderi", b.get("media_count"),
              "| site", b.get("website"), "|", (b.get("biography") or "").replace("\n", " ")[:90])
        for p in sosyal.paylasimlar(k, h, a):
            print("   ", (p.get("timestamp") or "")[:10], p.get("media_type"), (p.get("caption") or "").replace("\n", " ")[:110])
    except Exception as e:
        print("ADAY @" + k, "YOK", str(e)[:90])
if adaylar:
    sys.exit(0)
for k in json.load(open(os.path.join(os.path.dirname(__file__), "..", "sosyal.json")))["hesaplar"]:
    if not k.get("instagram"):
        continue
    try:
        m = sosyal.paylasimlar(k["instagram"], h, a, adet=3)
        print("@" + k["instagram"], "TAMAM", len(m), "paylasim; son:", m[0].get("timestamp") if m else "-")
    except Exception as e:
        print("@" + k["instagram"], "HATA", e)
