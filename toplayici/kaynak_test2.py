"""Gecici: Ozdilek bos sayfa nedeni (istemci adi mi, istek sikligi mi). Kaydetmez."""
import re, time, urllib.request, topla
K = [k for k in topla.site_haritasi(topla.MAGAZA_SITELERI["o"]["kategori_haritasi"]) if re.search(topla.MAGAZA_SITELERI["o"]["kategori_kabul"], k)]
K = K[100:160]
A = topla.UA
B = "Mozilla/5.0 (compatible; " + topla.UA.replace(" (", "; ") if "(" in topla.UA else topla.UA
print(A, "|", B)
def al(u, ua):
    t = time.time()
    h = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": ua, "Accept": "text/html,*/*", "Accept-Language": "tr-TR,tr;q=0.9"}), timeout=40).read().decode("utf-8", "replace")
    return "DOLU" if len(h) > 100000 else "bos", round(time.time() - t, 1)
i = 0
for ad, plan in (("A 10sn / B 10sn", [(A, 10), (B, 10)] * 7), ("B 3sn", [(B, 3)] * 10)):
    for ua, bekle in plan:
        time.sleep(bekle)
        try:
            print(ad, "A" if ua == A else "B", *al(K[i], ua), K[i][36:], flush=True)
        except Exception as e:
            print(ad, "hata", e, flush=True)
        i += 1
