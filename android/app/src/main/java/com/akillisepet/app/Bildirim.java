package com.akillisepet.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Locale;
import java.util.Set;
import java.util.TimeZone;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Arka plan bildirimleri: hedef fiyat, kampanya hatirlatma, son kullanma tarihi.
 * Sayfa listeyi AndroidBridge.bildirimAyarla ile verir; bu is birkac saatte bir herkese acik
 * fiyat dosyasini (fiyatlar.json) indirir ve hedefleri kontrol eder. Ayni olay icin bir kez bildirir.
 */
public class Bildirim extends JobService {
    static final int IS_ID = 7101;
    static final String KANAL = "firsat";
    static final String PREF = "bildirim";

    static void zamanla(Context c) {
        try {
            JobScheduler js = (JobScheduler) c.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js == null) return;
            for (JobInfo j : js.getAllPendingJobs()) if (j.getId() == IS_ID) return;
            JobInfo ji = new JobInfo.Builder(IS_ID, new ComponentName(c, Bildirim.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(4L * 3600 * 1000)
                .setPersisted(true)
                .build();
            js.schedule(ji);
        } catch (Exception ignored) { }
    }

    static void iptal(Context c) {
        try {
            JobScheduler js = (JobScheduler) c.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js != null) js.cancel(IS_ID);
        } catch (Exception ignored) { }
    }

    /** Ayni anahtar icin bir kez gosterir. true: gosterildi. */
    static synchronized boolean goster(Context c, String anahtar, String baslik, String metin) {
        if (anahtar == null || baslik == null) return false;
        SharedPreferences p = c.getSharedPreferences(PREF, Context.MODE_PRIVATE);
        Set<String> eski = p.getStringSet("gosterilen", new HashSet<String>());
        if (eski.contains(anahtar)) return false;
        try {
            NotificationManager nm = (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return false;
            if (Build.VERSION.SDK_INT >= 26) {
                NotificationChannel k = new NotificationChannel(KANAL, "Fırsatlar ve hatırlatmalar", NotificationManager.IMPORTANCE_DEFAULT);
                nm.createNotificationChannel(k);
            }
            Intent ac = new Intent(c, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
            PendingIntent pi = PendingIntent.getActivity(c, 0, ac, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(c, KANAL) : new Notification.Builder(c);
            b.setSmallIcon(android.R.drawable.stat_notify_more).setContentTitle(baslik).setContentText(metin)
                .setStyle(new Notification.BigTextStyle().bigText(metin)).setAutoCancel(true).setContentIntent(pi);
            nm.notify(anahtar.hashCode(), b.build());
        } catch (Exception e) { return false; }
        Set<String> yeni = new HashSet<String>(eski);
        if (yeni.size() > 400) yeni.clear();
        yeni.add(anahtar);
        p.edit().putStringSet("gosterilen", yeni).apply();
        return true;
    }

    @Override
    public boolean onStartJob(final JobParameters params) {
        new Thread(new Runnable() { public void run() {
            try { kontrol(Bildirim.this); } catch (Exception ignored) { }
            jobFinished(params, false);
        }}).start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) { return true; }

    static String bugun() {
        SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd", Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("Europe/Istanbul"));
        return f.format(new Date());
    }

    static String tl(double v) { return String.format(new Locale("tr", "TR"), "%,.2f TL", v); }

    static void kontrol(Context c) throws Exception {
        String ham = c.getSharedPreferences(PREF, Context.MODE_PRIVATE).getString("ayar", null);
        if (ham == null) return;
        JSONObject ayar = new JSONObject(ham);
        String b = bugun();
        // Hatirlatmalar: gunu gelmis (en fazla 3 gun gecikmeli) olanlar
        JSONArray h = ayar.optJSONArray("hatirlat");
        for (int i = 0; h != null && i < h.length(); i++) {
            JSONObject x = h.getJSONObject(i);
            String gun = x.optString("gun", "");
            if (gun.isEmpty() || gun.compareTo(b) > 0 || gunFark(b, gun) > 3) continue;
            goster(c, "h|" + x.optString("id"), x.optString("baslik"), x.optString("metin"));
        }
        JSONArray hedef = ayar.optJSONArray("hedefler");
        if (hedef == null || hedef.length() == 0) return;
        String adres = ayar.optString("fiyatUrl", "");
        if (!adres.startsWith("https://raw.githubusercontent.com/")) return;
        JSONObject v = new JSONObject(indir(adres + "fiyatlar.json"));
        JSONObject adlar = ayar.optJSONObject("adlar");
        for (int i = 0; i < hedef.length(); i++) {
            JSONObject x = hedef.getJSONObject(i);
            String kid = x.optString("kid"), sehir = x.optString("sehir");
            double hd = x.optDouble("hedef", 0);
            if (kid.isEmpty() || hd <= 0) continue;
            double[] en = { Double.MAX_VALUE }; String[] m = { null };
            JSONObject sh = v.optJSONObject("sehirler");
            tablo(sh == null ? null : sh.optJSONObject(sehir), kid, en, m, false);
            tablo(v.optJSONObject("site"), kid, en, m, true);
            tablo(v.optJSONObject("online"), kid, en, m, true);
            JSONArray fr = v.optJSONArray("firsatlar");
            for (int j = 0; fr != null && j < fr.length(); j++) {
                JSONObject f = fr.getJSONObject(j);
                if (!kid.equals(f.optString("urun")) || f.optBoolean("farkli_boyut", false)) continue;
                String fs = f.optString("sehir", ""), bas = f.optString("baslangic", ""), bit = f.optString("bitis", "");
                if (!(fs.isEmpty() || "null".equals(fs) || "online".equals(fs) || fs.equals(sehir))) continue;
                if (!bas.isEmpty() && !"null".equals(bas) && bas.compareTo(b) > 0) continue;
                if (!bit.isEmpty() && !"null".equals(bit) && bit.compareTo(b) < 0) continue;
                double p = f.optDouble("firsat_fiyati", 0);
                if (p > 0 && p < en[0]) { en[0] = p; m[0] = f.optString("market"); }
            }
            if (m[0] == null || en[0] > hd + 0.005) continue;
            String ad = adlar != null ? adlar.optString(m[0], m[0]) : m[0];
            goster(c, "hedef|" + x.optString("id") + "|" + Math.round(en[0]), x.optString("ad") + " hedefin altında",
                ad + ": " + tl(en[0]) + " · hedefin " + tl(hd));
        }
    }

    static void tablo(JSONObject t, String kid, double[] en, String[] m, boolean stokBak) {
        if (t == null) return;
        JSONObject u = t.optJSONObject(kid);
        if (u == null) return;
        Iterator<String> it = u.keys();
        while (it.hasNext()) {
            String k = it.next();
            JSONObject e = u.optJSONObject(k);
            if (e == null || "erisilemedi".equals(e.optString("durum"))) continue;
            if (stokBak && e.has("stok") && !e.optBoolean("stok", true)) continue;
            double p = e.optDouble("fiyat", 0), kart = e.optDouble("kart_fiyati", 0);
            if (kart > 0 && kart < p) p = kart;
            if (p > 0 && p < en[0]) { en[0] = p; m[0] = k; }
        }
    }

    static int gunFark(String a, String b) {
        try {
            SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd", Locale.US);
            return (int) ((f.parse(a).getTime() - f.parse(b).getTime()) / 86400000L);
        } catch (Exception e) { return 0; }
    }

    static String indir(String adres) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(adres).openConnection();
        try {
            c.setConnectTimeout(20000); c.setReadTimeout(30000);
            c.setRequestProperty("User-Agent", "AkilliSepet/1.0 (kisisel kullanim)");
            InputStream in = c.getInputStream();
            ByteArrayOutputStream b = new ByteArrayOutputStream(); byte[] t = new byte[16384]; int n;
            while ((n = in.read(t)) > 0 && b.size() < 20000000) b.write(t, 0, n);
            in.close();
            return b.toString("UTF-8");
        } finally { c.disconnect(); }
    }
}
