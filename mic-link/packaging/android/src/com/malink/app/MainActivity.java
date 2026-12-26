package com.malink.app;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.InputStream;

/**
 * MALIVE 手机端（呼叫端）APP：
 * 用系统 WebView 承载电脑端手机页面（https://电脑IP:8443），
 * 原生补上：首屏扫码/IP 添加、自签证书放行、麦克风/相机权限授予。
 */
public class MainActivity extends Activity {
    private static final String PREFS = "malink";
    private static final String KEY_URL = "server_url";
    private static final int REQ_PERM = 1001;
    private static final int REQ_SCAN_PERM = 1002;
    private static final String SCAN_ORIGIN = "https://malive.local/";

    private WebView web;
    private WebView scanWeb;
    private View setupView;
    private boolean scanning;
    private String lastRawAddress = "";
    private PermissionRequest pendingPerm;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON,
                WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().setStatusBarColor(Color.parseColor("#0a0d13"));
        getWindow().setNavigationBarColor(Color.parseColor("#0a0d13"));
        web = new WebView(this);
        configureWeb();
        setContentView(web);
        String url = prefs().getString(KEY_URL, "");
        if (url == null || url.length() == 0) {
            showSetup("");
        } else {
            showWeb(url);
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private void configureWeb() {
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(s.getUserAgentString() + " MALIVEApp/2.4.2");
        web.setBackgroundColor(Color.parseColor("#0a0d13"));
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedSslError(WebView view, android.webkit.SslErrorHandler handler, android.net.http.SslError error) {
                // 电脑端是自签名证书：APP 内直接放行（只连用户自己扫码或填写的电脑地址）
                handler.proceed();
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri u = request.getUrl();
                String sc = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
                return !(sc.equals("https") || sc.equals("http"));
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
                        handleWebPermission(request);
                    }
                });
            }
        });
    }

    private void handleWebPermission(PermissionRequest request) {
        String[] res = request.getResources();
        boolean needMic = false, needCam = false;
        for (String r : res) {
            if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r)) needMic = true;
            if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(r)) needCam = true;
        }
        if ((needMic && !has(Manifest.permission.RECORD_AUDIO))
                || (needCam && !has(Manifest.permission.CAMERA))) {
            pendingPerm = request;
            requestPermissions(new String[]{
                    Manifest.permission.RECORD_AUDIO,
                    Manifest.permission.CAMERA}, REQ_PERM);
            return;
        }
        request.grant(res);
    }

    private boolean has(String perm) {
        return checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED;
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_SCAN_PERM) {
            if (has(Manifest.permission.CAMERA)) {
                openScanner();
            } else {
                Toast.makeText(this, "没有相机权限，可在下方手动输入电脑 IP", Toast.LENGTH_LONG).show();
            }
            return;
        }
        if (requestCode != REQ_PERM) return;
        PermissionRequest p = pendingPerm;
        pendingPerm = null;
        if (p == null) return;
        boolean micOk = has(Manifest.permission.RECORD_AUDIO);
        boolean camOk = has(Manifest.permission.CAMERA);
        String[] res = p.getResources();
        boolean ok = true;
        for (String r : res) {
            if (PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(r) && !micOk) ok = false;
            if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(r) && !camOk) ok = false;
        }
        if (ok) {
            p.grant(res);
        } else {
            p.deny();
            Toast.makeText(this, "需要麦克风权限才能当无线麦克风，请在系统设置里允许", Toast.LENGTH_LONG).show();
        }
    }

    /** 首次启动 / 点返回键：傻瓜式添加页，扫码为主、IP 为备用。 */
    private void showSetup(String current) {
        scanning = false;
        lastRawAddress = current == null ? "" : current;

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.parseColor("#0a0d13"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        int pad = dp(28);
        root.setPadding(pad, dp(72), pad, dp(32));
        scroll.addView(root, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView title = new TextView(this);
        title.setText("MALIVE");
        title.setTextColor(Color.parseColor("#f0d9a8"));
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 36);
        title.setGravity(Gravity.CENTER);
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("手机当电脑的无线麦克风");
        sub.setTextColor(Color.parseColor("#8a8f9c"));
        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, dp(8), 0, dp(34));
        root.addView(sub);

        Button scanBtn = primaryButton("扫码添加电脑", 58, 18);
        root.addView(scanBtn, matchLp(0, 0));

        TextView scanTip = mutedText("点一下，对准电脑托盘里的二维码", 13, Gravity.CENTER);
        scanTip.setPadding(0, dp(10), 0, dp(24));
        root.addView(scanTip);

        TextView divider = mutedText("— 或手动输入 —", 12, Gravity.CENTER);
        divider.setPadding(0, 0, 0, dp(18));
        root.addView(divider);

        TextView lab = new TextView(this);
        lab.setText("电脑 IP 地址");
        lab.setTextColor(Color.parseColor("#e9e4d8"));
        lab.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        root.addView(lab);

        final EditText ed = new EditText(this);
        ed.setHint("例如 192.168.16.100:8443");
        ed.setText(lastRawAddress);
        ed.setTextColor(Color.parseColor("#e9e4d8"));
        ed.setHintTextColor(Color.parseColor("#5d6270"));
        ed.setSingleLine(true);
        ed.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        ed.setBackgroundColor(Color.parseColor("#12151d"));
        ed.setPadding(dp(14), dp(14), dp(14), dp(14));
        LinearLayout.LayoutParams editLp = matchLp(dp(10), dp(18));
        ed.setLayoutParams(editLp);
        root.addView(ed);

        Button connectBtn = secondaryButton("连接电脑", 54, 17);
        connectBtn.setLayoutParams(matchLp(0, 0));
        root.addView(connectBtn);

        TextView tip = mutedText("手机和电脑连同一个 Wi-Fi；连不上时再检查 IP 和端口。", 12.5f, Gravity.CENTER);
        tip.setPadding(0, dp(20), 0, 0);
        root.addView(tip);

        scanBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                if (has(Manifest.permission.CAMERA)) {
                    openScanner();
                } else {
                    requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_SCAN_PERM);
                }
            }
        });

        connectBtn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                connectFromRaw(ed.getText().toString());
            }
        });

        setupView = scroll;
        setContentView(scroll);
        askMicPermissionQuietly();
    }

    private Button primaryButton(String text, int heightDp, int textSp) {
        Button btn = new Button(this);
        btn.setText(text);
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, textSp);
        btn.setTextColor(Color.parseColor("#1a1408"));
        btn.setBackgroundColor(Color.parseColor("#d3b078"));
        btn.setAllCaps(false);
        btn.setStateListAnimator(null);
        LinearLayout.LayoutParams lp = matchLp(0, 0);
        lp.height = dp(heightDp);
        btn.setLayoutParams(lp);
        return btn;
    }

    private Button secondaryButton(String text, int heightDp, int textSp) {
        Button btn = new Button(this);
        btn.setText(text);
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, textSp);
        btn.setTextColor(Color.parseColor("#f0d9a8"));
        btn.setBackgroundColor(Color.parseColor("#171b25"));
        btn.setAllCaps(false);
        btn.setStateListAnimator(null);
        LinearLayout.LayoutParams lp = matchLp(0, 0);
        lp.height = dp(heightDp);
        btn.setLayoutParams(lp);
        return btn;
    }

    private TextView mutedText(String text, float sp, int gravity) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextColor(Color.parseColor("#8a8f9c"));
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        tv.setGravity(gravity);
        tv.setLineSpacing(dp(3), 1.05f);
        return tv;
    }

    private LinearLayout.LayoutParams matchLp(int topDp, int bottomDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(topDp);
        lp.bottomMargin = dp(bottomDp);
        return lp;
    }

    private void connectFromRaw(String raw) {
        String url = normalize(raw);
        if (url == null) {
            Toast.makeText(this, "地址不对，填电脑IP:8443，例如 192.168.16.100:8443", Toast.LENGTH_LONG).show();
            return;
        }
        lastRawAddress = raw == null ? "" : raw.trim();
        prefs().edit().putString(KEY_URL, url).apply();
        showWeb(url);
    }

    private void openScanner() {
        scanning = true;
        if (scanWeb == null) {
            scanWeb = new WebView(this);
            WebSettings s = scanWeb.getSettings();
            s.setJavaScriptEnabled(true);
            s.setDomStorageEnabled(true);
            s.setMediaPlaybackRequiresUserGesture(false);
            s.setAllowFileAccess(false);
            s.setAllowContentAccess(false);
            scanWeb.setBackgroundColor(Color.parseColor("#0a0d13"));
            scanWeb.setWebViewClient(new WebViewClient() {
                @Override
                public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                    Uri u = request.getUrl();
                    if (u != null && "malive.local".equals(u.getHost())) {
                        String path = u.getPath();
                        if (path == null || path.equals("/") || path.equals("/scan.html")) {
                            return assetResponse("scan.html", "text/html; charset=utf-8");
                        }
                        if (path.equals("/jsqr.js")) {
                            return assetResponse("jsqr.js", "application/javascript; charset=utf-8");
                        }
                    }
                    return null;
                }

                @Override
                public void onReceivedSslError(WebView view, android.webkit.SslErrorHandler handler, android.net.http.SslError error) {
                    handler.cancel();
                }
            });
            scanWeb.setWebChromeClient(new WebChromeClient() {
                @Override
                public void onPermissionRequest(final PermissionRequest request) {
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            handleWebPermission(request);
                        }
                    });
                }
            });
            scanWeb.addJavascriptInterface(new Object() {
                @JavascriptInterface
                public void onQr(final String payload) {
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            handleScannedPayload(payload);
                        }
                    });
                }

                @JavascriptInterface
                public void cancel() {
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            closeScanner();
                        }
                    });
                }

                @JavascriptInterface
                public void onCameraError(String message) {
                    runOnUiThread(new Runnable() {
                        @Override
                        public void run() {
                            Toast.makeText(MainActivity.this, "相机打不开，可改用手动输入 IP", Toast.LENGTH_LONG).show();
                            closeScanner();
                        }
                    });
                }
            }, "MaliveNative");
        }
        setContentView(scanWeb);
        scanWeb.loadUrl(SCAN_ORIGIN + "scan.html");
    }

    private WebResourceResponse assetResponse(String name, String mime) {
        try {
            InputStream is = getAssets().open(name);
            return new WebResourceResponse(mime, "UTF-8", is);
        } catch (Exception e) {
            return new WebResourceResponse(mime, "UTF-8", null);
        }
    }

    private void handleScannedPayload(String payload) {
        String url = normalizeQrPayload(payload);
        if (url == null) {
            Toast.makeText(this, "没识别到有效电脑二维码，请重扫或手动输入 IP", Toast.LENGTH_LONG).show();
            if (scanWeb != null) {
                scanWeb.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        if (scanning && scanWeb != null) scanWeb.reload();
                    }
                }, 700);
            }
            return;
        }
        scanning = false;
        lastRawAddress = url.replace("https://", "").replace("http://", "").replaceAll("/$", "");
        prefs().edit().putString(KEY_URL, url).apply();
        showWeb(url);
    }

    private void closeScanner() {
        scanning = false;
        if (scanWeb != null) {
            try {
                scanWeb.evaluateJavascript("window.__stopScanner && window.__stopScanner();", null);
            } catch (Exception ignored) {
            }
            scanWeb.stopLoading();
            scanWeb.loadUrl("about:blank");
        }
        showSetup(lastRawAddress);
    }

    private static String normalizeQrPayload(String raw) {
        if (raw == null) return null;
        String text = raw.trim();
        if (text.length() == 0) return null;
        if (text.startsWith("{")) {
            try {
                JSONObject o = new JSONObject(text);
                String ip = firstNonEmpty(o.optString("ip"), o.optString("host"), o.optString("address"));
                int port = o.optInt("port", 8443);
                if (ip == null) return null;
                if (port <= 0 || port > 65535) port = 8443;
                return normalize(ip + ":" + port);
            } catch (Exception ignored) {
                return null;
            }
        }
        return normalize(text);
    }

    private static String firstNonEmpty(String... values) {
        if (values == null) return null;
        for (String v : values) {
            if (v != null && v.trim().length() > 0) return v.trim();
        }
        return null;
    }

    private static String normalize(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        if (s.length() == 0) return null;
        // 允许直接粘贴二维码里的 https://ip:port、纯 ip[:port]，或 JSON 中取出的地址。
        if (s.startsWith("http://")) s = s.substring(7);
        if (s.startsWith("https://")) s = s.substring(8);
        int slash = s.indexOf('/');
        if (slash >= 0) s = s.substring(0, slash);
        if (s.length() == 0) return null;
        if (s.indexOf(':') < 0) s = s + ":8443";
        if (s.contains(" ") || s.contains("：")) return null;
        return "https://" + s + "/";
    }

    private void askMicPermissionQuietly() {
        if (!has(Manifest.permission.RECORD_AUDIO)) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_PERM);
        }
    }

    private void showWeb(String url) {
        scanning = false;
        setupView = null;
        if (scanWeb != null) {
            try {
                scanWeb.evaluateJavascript("window.__stopScanner && window.__stopScanner();", null);
            } catch (Exception ignored) {
            }
            scanWeb.stopLoading();
            scanWeb.loadUrl("about:blank");
        }
        setContentView(web);
        askMicPermissionQuietly();
        if (!url.equals(web.getUrl())) {
            web.loadUrl(url);
        }
    }

    @Override
    public void onBackPressed() {
        if (scanning) {
            closeScanner();
            return;
        }
        if (setupView != null) {
            super.onBackPressed();
            return;
        }
        // 根页面按返回：回到配置页（可扫码或改电脑地址），不直接退出。
        String cur = prefs().getString(KEY_URL, "");
        if (cur != null && cur.length() > 0) {
            String s = cur.replace("https://", "").replace("http://", "");
            if (s.endsWith("/")) s = s.substring(0, s.length() - 1);
            showSetup(s);
        } else {
            showSetup("");
        }
    }

    @Override
    protected void onDestroy() {
        if (scanWeb != null) {
            scanWeb.destroy();
            scanWeb = null;
        }
        if (web != null) {
            web.destroy();
        }
        super.onDestroy();
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }
}
