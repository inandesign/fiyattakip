"""GEMINI_API_KEY secret'ini dener; anahtari asla yazdirmaz."""
import json, os, urllib.request, urllib.error

import katalog

a = os.environ.get("GEMINI_API_KEY", "")
print("uzunluk", len(a), "bosluk/tirnak var" if a != a.strip().strip('"').strip("'") else "temiz", "AIza ile basliyor" if a.strip().startswith("AIza") else "AIza ile BASLAMIYOR")
a = a.strip().strip('"').strip("'").strip()
for m in ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]:
    g = json.dumps({"contents": [{"parts": [{"text": "Sadece OK yaz"}]}]}).encode()
    r = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent", data=g,
                               headers={"Content-Type": "application/json", "x-goog-api-key": a})
    try:
        with urllib.request.urlopen(r, timeout=60) as y:
            print(m, "TAMAM", y.status)
    except urllib.error.HTTPError as e:
        h = json.loads(e.read().decode()).get("error", {})
        print(m, "HATA", e.code, h.get("message", "")[:200], "| kota:", katalog.kota_adlari(h) or "-")
