package com.akillisepet.app;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.webkit.JavascriptInterface;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.provider.MediaStore;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import java.io.File;
import java.util.Locale;
import android.speech.RecognizerIntent;
import android.speech.tts.TextToSpeech;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import org.json.JSONObject;
import java.util.ArrayList;
import android.view.Window;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Build;
import android.util.Base64;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.view.View;
import android.view.WindowInsets;
import android.widget.FrameLayout;
import android.window.OnBackInvokedCallback;
import android.window.OnBackInvokedDispatcher;

public class MainActivity extends Activity {
    private WebView web;
    private static final int REQ_FILE = 41;
    private static final int REQ_SES = 42;
    private TextToSpeech tts;
    private boolean ttsHazir;
    private String ttsBekleyen;
    private ValueCallback<Uri[]> fileCb;
    private Uri camUri;
    private File camFile;
    private String bekleyenPaylasim;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        Window w = getWindow();
        w.setStatusBarColor(Color.parseColor("#D63A24"));
        w.setNavigationBarColor(Color.BLACK);

        web = new WebView(this);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(true);
        s.setTextZoom(100);
        web.addJavascriptInterface(new Bridge(), "AndroidBridge");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                return openOutside(req.getUrl());
            }
            @SuppressWarnings("deprecation")
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return openOutside(Uri.parse(url));
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams params) {
                return openChooser(cb);
            }
        });
        // Android 15+ (hedef API 35/36): pencere kenardan kenaradir; durum/gezinme cubugu ve klavye
        // kadar ic bosluk verilir, cubuklarin arkasi uygulama rengiyle boyanir.
        final FrameLayout kok = new FrameLayout(this);
        kok.setBackgroundColor(Color.BLACK);
        final View ust = new View(this);
        ust.setBackgroundColor(Color.parseColor("#D63A24"));
        kok.addView(ust, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, 0));
        kok.addView(web, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        if (Build.VERSION.SDK_INT >= 35) {
            // kirmizi ust cubuk uzerinde acik renkli simgeler
            if (w.getInsetsController() != null) w.getInsetsController().setSystemBarsAppearance(0,
                android.view.WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS | android.view.WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
            kok.setOnApplyWindowInsetsListener(new View.OnApplyWindowInsetsListener() {
                @Override
                public WindowInsets onApplyWindowInsets(View v, WindowInsets ins) {
                    android.graphics.Insets b = ins.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                    FrameLayout.LayoutParams ul = (FrameLayout.LayoutParams) ust.getLayoutParams();
                    ul.height = b.top; ust.setLayoutParams(ul);
                    FrameLayout.LayoutParams wl = (FrameLayout.LayoutParams) web.getLayoutParams();
                    wl.setMargins(b.left, b.top, b.right, b.bottom); web.setLayoutParams(wl);
                    return WindowInsets.CONSUMED;
                }
            });
        }
        setContentView(kok);
        // Android 13+ geri hareketi (hedef API 36'da onBackPressed artik cagrilmiyor)
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT,
                new OnBackInvokedCallback() {
                    @Override
                    public void onBackInvoked() { geri(); }
                });
        }
        if (state != null) web.restoreState(state);
        else web.loadUrl("file:///android_asset/www/index.html");
        paylasimIsle(getIntent());
    }

    /** Baska uygulamadan "Paylas -> Sepet" ile gelen resim: kucultulup sayfaya data URL olarak verilir. */
    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        paylasimIsle(intent);
    }

    private void paylasimIsle(Intent intent) {
        if (intent == null || !Intent.ACTION_SEND.equals(intent.getAction())) return;
        String tur = intent.getType();
        if (tur == null || !tur.startsWith("image/")) return;
        final Uri uri;
        try { uri = (Uri) intent.getParcelableExtra(Intent.EXTRA_STREAM); } catch (Exception e) { return; }
        if (uri == null) return;
        intent.setAction(Intent.ACTION_MAIN); // dondurulunce tekrar islenmesin
        new Thread(new Runnable() { public void run() {
            String veri = resimDataUrl(uri);
            if (veri == null) return;
            bekleyenPaylasim = veri;
            final String js = "window.__paylasim&&(window.__paylasim(" + JSONObject.quote(veri) + "),true)";
            runOnUiThread(new Runnable() { public void run() {
                web.evaluateJavascript(js, new ValueCallback<String>() {
                    public void onReceiveValue(String v) { if ("true".equals(v)) bekleyenPaylasim = null; }
                });
            }});
        }}).start();
    }

    private String resimDataUrl(Uri uri) {
        try {
            BitmapFactory.Options o = new BitmapFactory.Options();
            o.inJustDecodeBounds = true;
            InputStream in = getContentResolver().openInputStream(uri);
            BitmapFactory.decodeStream(in, null, o); in.close();
            int olcek = 1;
            while (Math.max(o.outWidth, o.outHeight) / (olcek * 2) >= 1280) olcek *= 2;
            BitmapFactory.Options o2 = new BitmapFactory.Options();
            o2.inSampleSize = olcek;
            in = getContentResolver().openInputStream(uri);
            Bitmap bm = BitmapFactory.decodeStream(in, null, o2); in.close();
            if (bm == null) return null;
            ByteArrayOutputStream b = new ByteArrayOutputStream();
            bm.compress(Bitmap.CompressFormat.JPEG, 85, b);
            return "data:image/jpeg;base64," + Base64.encodeToString(b.toByteArray(), Base64.NO_WRAP);
        } catch (Exception e) { return null; }
    }

    /** Fotograf/barkod: kamerayla cek ya da galeriden sec. */
    private boolean openChooser(ValueCallback<Uri[]> cb) {
        if (fileCb != null) fileCb.onReceiveValue(null);
        fileCb = cb;
        ArrayList<Intent> extra = new ArrayList<>();
        try {
            File dir = new File(getCacheDir(), "foto");
            dir.mkdirs();
            camFile = new File(dir, "cekim.jpg");
            camFile.delete();
            camUri = Uri.parse("content://" + FotoProvider.AUTH + "/cekim.jpg");
            Intent cam = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
            cam.putExtra(MediaStore.EXTRA_OUTPUT, camUri);
            cam.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
            cam.setClipData(ClipData.newRawUri("", camUri));
            if (cam.resolveActivity(getPackageManager()) != null) extra.add(cam);
        } catch (Exception e) { camUri = null; }
        Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
        pick.addCategory(Intent.CATEGORY_OPENABLE);
        pick.setType("image/*");
        Intent chooser = Intent.createChooser(pick, "Fotoğraf");
        chooser.putExtra(Intent.EXTRA_INITIAL_INTENTS, extra.toArray(new Intent[0]));
        try {
            startActivityForResult(chooser, REQ_FILE);
        } catch (Exception e) {
            fileCb = null;
            return false;
        }
        return true;
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req == REQ_SES) {
            String metin = null;
            if (res == RESULT_OK && data != null) {
                ArrayList<String> l = data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
                if (l != null && !l.isEmpty()) metin = l.get(0);
            }
            web.evaluateJavascript("window.__sesSonuc&&window.__sesSonuc(" + (metin == null ? "null" : org.json.JSONObject.quote(metin)) + ")", null);
            return;
        }
        if (req != REQ_FILE || fileCb == null) return;
        Uri[] out = null;
        if (res == RESULT_OK) {
            if (data != null && data.getData() != null) out = new Uri[]{ data.getData() };
            else if (camFile != null && camFile.length() > 0) out = new Uri[]{ camUri };
        }
        fileCb.onReceiveValue(out);
        fileCb = null;
    }

    /** Sayfadaki "Listeyi kopyala" icin telefonun panosuna yazar. */
    private class Bridge {
        /** Uygulama durumunu (sepet, favoriler, kendi urunler) WebView disinda da sakla. */
        @JavascriptInterface
        public void yedekle(String json) {
            try {
                if (json == null || json.length() < 20) return;
                getSharedPreferences("durum", MODE_PRIVATE).edit().putString("akilli-sepet", json).apply();
            } catch (Exception ignored) { }
        }

        @JavascriptInterface
        public String geriYukle() {
            try { return getSharedPreferences("durum", MODE_PRIVATE).getString("akilli-sepet", null); }
            catch (Exception e) { return null; }
        }

        /**
         * Telefonun kendi baglantisiyla JSON POST istegi (canli market aramasi icin).
         * Yalniz izinli adreslere gider; sonuc window.__agYanit(id, durum, govde) ile sayfaya doner.
         */
        @JavascriptInterface
        public boolean istek(final String id, final String adres, final String govde) {
            if (id == null || adres == null || !adres.startsWith("https://api.marketfiyati.org.tr/")) return false;
            new Thread(new Runnable() { public void run() {
                int durum = 0; String cevap = "";
                HttpURLConnection c = null;
                try {
                    c = (HttpURLConnection) new URL(adres).openConnection();
                    c.setConnectTimeout(15000); c.setReadTimeout(20000);
                    c.setRequestMethod("POST"); c.setDoOutput(true);
                    c.setRequestProperty("Content-Type", "application/json");
                    c.setRequestProperty("Accept", "application/json");
                    c.setRequestProperty("Accept-Language", "tr-TR,tr;q=0.9");
                    c.setRequestProperty("User-Agent", "AkilliSepet/1.0 (kisisel kullanim)");
                    OutputStream o = c.getOutputStream(); o.write((govde == null ? "{}" : govde).getBytes("UTF-8")); o.close();
                    durum = c.getResponseCode();
                    InputStream in = durum >= 400 ? c.getErrorStream() : c.getInputStream();
                    if (in != null) {
                        ByteArrayOutputStream b = new ByteArrayOutputStream(); byte[] t = new byte[8192]; int n;
                        while ((n = in.read(t)) > 0 && b.size() < 4000000) b.write(t, 0, n);
                        in.close(); cevap = b.toString("UTF-8");
                    }
                } catch (Exception e) { durum = -1; cevap = String.valueOf(e.getClass().getSimpleName() + ": " + e.getMessage()); }
                finally { if (c != null) c.disconnect(); }
                final String js = "window.__agYanit&&window.__agYanit(" + JSONObject.quote(id) + "," + durum + "," + JSONObject.quote(cevap) + ")";
                runOnUiThread(new Runnable() { public void run() { web.evaluateJavascript(js, null); } });
            }}).start();
            return true;
        }

        /**
         * Telefonun kendi baglantisiyla sayfa okuma (GET). Yalniz sunucudan okunamayan zincir marketlerin
         * sitelerine ve robots.txt'nin yasaklamadigi yollara gider (arama sayfalari yasak). Engel asilmaya
         * calisilmaz: tarayici taklidi yok, Cloudflare sinavi cozulmez; sonuc oldugu gibi
         * window.__agYanit(id, durum, govde) ile sayfaya doner.
         */
        @JavascriptInterface
        public boolean sayfaAl(final String id, final String adres) {
            if (id == null || adres == null) return false;
            if (!(adres.startsWith("https://www.a101.com.tr/") || adres.startsWith("https://www.carrefoursa.com/"))) return false;
            if (adres.contains("/arama") || adres.contains("opf=") || adres.contains("/search")) return false;
            new Thread(new Runnable() { public void run() {
                int durum = 0; String cevap = "";
                HttpURLConnection c = null;
                try {
                    c = (HttpURLConnection) new URL(adres).openConnection();
                    c.setConnectTimeout(15000); c.setReadTimeout(25000);
                    c.setRequestProperty("Accept", "text/html,application/xml,text/plain,*/*");
                    c.setRequestProperty("Accept-Language", "tr-TR,tr;q=0.9");
                    c.setRequestProperty("User-Agent", "AkilliSepet/1.0 (kisisel kullanim)");
                    durum = c.getResponseCode();
                    InputStream in = durum >= 400 ? c.getErrorStream() : c.getInputStream();
                    if (in != null) {
                        ByteArrayOutputStream b = new ByteArrayOutputStream(); byte[] t = new byte[8192]; int n;
                        while ((n = in.read(t)) > 0 && b.size() < 6000000) b.write(t, 0, n);
                        in.close(); cevap = b.toString("UTF-8");
                    }
                } catch (Exception e) { durum = -1; cevap = String.valueOf(e.getClass().getSimpleName() + ": " + e.getMessage()); }
                finally { if (c != null) c.disconnect(); }
                final String js = "window.__agYanit&&window.__agYanit(" + JSONObject.quote(id) + "," + durum + "," + JSONObject.quote(cevap) + ")";
                runOnUiThread(new Runnable() { public void run() { web.evaluateJavascript(js, null); } });
            }}).start();
            return true;
        }

        /** Sesle yazma: telefonun ses tanima ekranini acar (izin gerekmez); sonuc window.__sesSonuc(metin). */
        @JavascriptInterface
        public boolean sesliYaz() {
            final Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
            i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, "tr-TR");
            i.putExtra(RecognizerIntent.EXTRA_PROMPT, "Asistana söyle");
            if (i.resolveActivity(getPackageManager()) == null) return false;
            runOnUiThread(new Runnable() { public void run() {
                try { startActivityForResult(i, REQ_SES); }
                catch (Exception e) { web.evaluateJavascript("window.__sesSonuc&&window.__sesSonuc(null)", null); }
            }});
            return true;
        }

        /** Sesli yanit: telefonun Turkce metin okuma motoru. */
        @JavascriptInterface
        public void seslendir(final String metin) {
            runOnUiThread(new Runnable() { public void run() {
                if (metin == null || metin.isEmpty()) return;
                if (tts == null) {
                    ttsBekleyen = metin;
                    tts = new TextToSpeech(MainActivity.this, new TextToSpeech.OnInitListener() {
                        public void onInit(int durum) {
                            ttsHazir = durum == TextToSpeech.SUCCESS;
                            if (ttsHazir) { tts.setLanguage(new Locale("tr", "TR")); if (ttsBekleyen != null) tts.speak(ttsBekleyen, TextToSpeech.QUEUE_FLUSH, null, "asistan"); }
                            ttsBekleyen = null;
                        }
                    });
                } else if (ttsHazir) tts.speak(metin, TextToSpeech.QUEUE_FLUSH, null, "asistan");
                else ttsBekleyen = metin;
            }});
        }

        @JavascriptInterface
        public void sustur() {
            runOnUiThread(new Runnable() { public void run() { if (tts != null) tts.stop(); } });
        }

        /** Sayfa acilirken bekleyen paylasimi alir (varsa) ve temizler. */
        @JavascriptInterface
        public String paylasimAl() {
            String v = bekleyenPaylasim; bekleyenPaylasim = null; return v;
        }

        /** Hedef fiyat / hatirlatma listesi: arka plan isi bunlari kontrol eder. */
        @JavascriptInterface
        public void bildirimAyarla(String json) {
            try {
                if (json == null) return;
                JSONObject a = new JSONObject(json);
                getSharedPreferences(Bildirim.PREF, MODE_PRIVATE).edit().putString("ayar", json).apply();
                boolean var = (a.optJSONArray("hedefler") != null && a.optJSONArray("hedefler").length() > 0)
                    || (a.optJSONArray("hatirlat") != null && a.optJSONArray("hatirlat").length() > 0);
                if (var) { izinIste(); Bildirim.zamanla(MainActivity.this); }
                else Bildirim.iptal(MainActivity.this);
            } catch (Exception ignored) { }
        }

        /** Uygulama acikken hemen bildirim (ayni anahtar icin bir kez). */
        @JavascriptInterface
        public boolean bildir(String anahtar, String baslik, String metin) {
            izinIste();
            return Bildirim.goster(MainActivity.this, anahtar, baslik, metin);
        }

        @JavascriptInterface
        public boolean copy(String text) {
            try {
                ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                cm.setPrimaryClip(ClipData.newPlainText("Akilli sepet", text));
                return true;
            } catch (Exception e) { return false; }
        }
    }

    private boolean izinSoruldu;
    /** Android 13+: bildirim izni bir kez sorulur. */
    private void izinIste() {
        if (Build.VERSION.SDK_INT < 33 || izinSoruldu) return;
        izinSoruldu = true;
        runOnUiThread(new Runnable() { public void run() {
            try {
                if (checkSelfPermission("android.permission.POST_NOTIFICATIONS") != android.content.pm.PackageManager.PERMISSION_GRANTED)
                    requestPermissions(new String[]{ "android.permission.POST_NOTIFICATIONS" }, 43);
            } catch (Exception ignored) { }
        }});
    }

    /** Market siteleri gibi dis baglantilar telefonun tarayicisinda acilir. */
    private boolean openOutside(Uri uri) {
        String scheme = uri.getScheme();
        if ("file".equals(scheme)) return false;
        try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); } catch (Exception ignored) { }
        return true;
    }

    @Override
    protected void onDestroy() {
        if (tts != null) { tts.shutdown(); tts = null; }
        super.onDestroy();
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        web.saveState(out);
    }

    @SuppressWarnings("deprecation")
    @Override
    public void onBackPressed() { geri(); }

    private void geri() {
        if (web.canGoBack()) web.goBack();
        else moveTaskToBack(true);
    }
}
