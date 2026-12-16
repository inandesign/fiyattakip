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
for k in json.load(open(os.path.join(os.path.dirname(__file__), "..", "sosyal.json")))["hesaplar"]:
    if not k.get("instagram"):
        continue
    try:
        m = sosyal.paylasimlar(k["instagram"], h, a, adet=3)
        print("@" + k["instagram"], "TAMAM", len(m), "paylasim; son:", m[0].get("timestamp") if m else "-")
    except Exception as e:
        print("@" + k["instagram"], "HATA", e)
