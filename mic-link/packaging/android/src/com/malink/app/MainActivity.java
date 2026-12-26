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
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Malink 手机端（呼叫端）APP：
 * 用系统 WebView 承载 Malink 手机页面（https://电脑IP:8443），
 * 原生补上：电脑地址首次配置/随时修改、自签证书放行、麦克风/相机权限授予。
 */
public class MainActivity extends Activity {
    private static final String PREFS = "malink";
    private static final String KEY_URL = "server_url";
    private static final int REQ_PERM = 1001;

    private WebView web;
    private View setupView;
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
        s.setUserAgentString(s.getUserAgentString() + " MalinkApp/2.3.0");
        web.setBackgroundColor(Color.parseColor("#0a0d13"));
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedSslError(WebView view, android.webkit.SslErrorHandler handler, android.net.http.SslError error) {
                // 电脑端是自签名证书：APP 内直接放行（只连用户自己填写的电脑地址）
                handler.proceed();
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri u = request.getUrl();
                String sc = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
                if (sc.equals("https") || sc.equals("http")) {
                    return false;
                }
                return true; // 其他 scheme（如 mailto:）交给系统
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(new Runnable() {
                    @Override
                    public void run() {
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
                });
            }
        });
    }

    private boolean has(String perm) {
        return checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED;
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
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

    /** 首次启动 / 点返回键：原生配置页，填电脑地址 */
    private void showSetup(String current) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setBackgroundColor(Color.parseColor("#0a0d13"));
        int pad = dp(28);
        root.setPadding(pad, dp(90), pad, pad);

        TextView title = new TextView(this);
        title.setText("Malink");
        title.setTextColor(Color.parseColor("#f0d9a8"));
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 34);
        title.setGravity(Gravity.CENTER);
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("手机当电脑的无线麦克风 · 呼叫端");
        sub.setTextColor(Color.parseColor("#8a8f9c"));
        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, dp(8), 0, dp(36));
        root.addView(sub);

        TextView lab = new TextView(this);
        lab.setText("电脑端地址（电脑托盘二维码窗口里显示）");
        lab.setTextColor(Color.parseColor("#e9e4d8"));
        lab.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        root.addView(lab);

        final EditText ed = new EditText(this);
        ed.setHint("例如 192.168.16.100:8443");
        ed.setText(current);
        ed.setTextColor(Color.parseColor("#e9e4d8"));
        ed.setHintTextColor(Color.parseColor("#5d6270"));
        ed.setSingleLine(true);
        ed.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        ed.setBackgroundColor(Color.parseColor("#12151d"));
        ed.setPadding(dp(14), dp(14), dp(14), dp(14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(10);
        lp.bottomMargin = dp(24);
        ed.setLayoutParams(lp);
        root.addView(ed);

        Button btn = new Button(this);
        btn.setText("连接电脑");
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
        btn.setTextColor(Color.parseColor("#1a1408"));
        btn.setBackgroundColor(Color.parseColor("#d3b078"));
        btn.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(54)));
        root.addView(btn);

        TextView tip = new TextView(this);
        tip.setText("提示：手机和电脑要连同一个 Wi-Fi。\n进入后点底部 ＋ → 扫码或填 IP 可切换多台电脑。");
        tip.setTextColor(Color.parseColor("#8a8f9c"));
        tip.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        tip.setPadding(0, dp(22), 0, 0);
        root.addView(tip);

        btn.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                String url = normalize(ed.getText().toString());
                if (url == null) {
                    Toast.makeText(MainActivity.this, "地址不对，填电脑IP:8443，例如 192.168.16.100:8443", Toast.LENGTH_LONG).show();
                    return;
                }
                prefs().edit().putString(KEY_URL, url).apply();
                showWeb(url);
            }
        });

        setupView = root;
        setContentView(root);
        askPermsQuietly();
    }

    private static String normalize(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        if (s.length() == 0) return null;
        // 允许直接粘贴二维码里的 https://ip:port 或 纯 ip[:port]
        if (s.startsWith("http://")) s = s.substring(7);
        if (s.startsWith("https://")) s = s.substring(8);
        int slash = s.indexOf('/');
        if (slash >= 0) s = s.substring(0, slash);
        if (s.length() == 0) return null;
        if (s.indexOf(':') < 0) s = s + ":8443";
        if (s.contains(" ") || s.contains("：")) return null;
        return "https://" + s + "/";
    }

    private void askPermsQuietly() {
        if (!has(Manifest.permission.RECORD_AUDIO) || !has(Manifest.permission.CAMERA)) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO, Manifest.permission.CAMERA}, REQ_PERM + 1);
        }
    }

    private void showWeb(String url) {
        setupView = null;
        setContentView(web);
        askPermsQuietly();
        if (!url.equals(web.getUrl())) {
            web.loadUrl(url);
        }
    }

    @Override
    public void onBackPressed() {
        if (setupView != null) {
            super.onBackPressed();
            return;
        }
        // 根页面按返回：回到配置页（可改电脑地址），不直接退出
        String cur = prefs().getString(KEY_URL, "");
        if (cur != null && cur.length() > 0) {
            String s = cur.replace("https://", "").replace("http://", "");
            if (s.endsWith("/")) s = s.substring(0, s.length() - 1);
            showSetup(s);
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.destroy();
        }
        super.onDestroy();
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }
}