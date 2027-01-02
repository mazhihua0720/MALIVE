package com.malink.app;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.net.http.SslError;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.SslErrorHandler;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.net.URL;
import java.security.SecureRandom;
import java.security.cert.X509Certificate;
import java.util.Enumeration;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import javax.net.ssl.HttpsURLConnection;
import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

public class MainActivity extends Activity {
    private static final int REQ_CAMERA = 101;
    private static final int REQ_MIC = 102;
    private static final String PREFS = "malink";
    private static final String KEY_URL = "server_url";
    private static final String KEY_CONFIG_VERSION = "config_version";
    private static final int CONFIG_VERSION = 248;
    private static final int DEFAULT_PORT = 8443;
    // 当前电脑的蒲公英外网组网地址；公网中继上线后可换成域名。
    private static final String EXTERNAL_HOST = "172.16.1.204";
    private static final String DEFAULT_EXTERNAL_URL =
            "https://" + EXTERNAL_HOST + ":" + DEFAULT_PORT + "/";
    private static final String UPDATE_PREFS = "malink_update";
    private static final String KEY_DOWNLOAD_ID = "download_id";
    private static final String KEY_PENDING_APK = "pending_apk";
    private static final String RELEASE_API =
            "https://api.github.com/repos/mazhihua0720/MALIVE/releases/latest";
    private static final Pattern HOST_PORT =
            Pattern.compile("^(?i)(?:https?://)?([a-z0-9.\\-\\[\\]:]+?)(?::(\\d+))?/?$");

    private WebView web;
    private View setupView;
    private View errorView;
    private EditText urlEdit;
    private TextView setupMsg;
    private boolean scanning;
    private boolean checking;
    private int connectSeq;
    private String currentUrl;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private long downloadId = -1;
    private boolean waitingInstallPermission;
    private BroadcastReceiver downloadReceiver;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setBackgroundDrawableResource(android.R.color.background_dark);
        registerDownloadReceiver();

        SharedPreferences sp = prefs();
        String saved = sp.getString(KEY_URL, "");
        int configVersion = sp.getInt(KEY_CONFIG_VERSION, 0);
        if (configVersion < CONFIG_VERSION || isObsoleteLanUrl(saved)) {
            saved = DEFAULT_EXTERNAL_URL;
            sp.edit()
                    .putString(KEY_URL, saved)
                    .putInt(KEY_CONFIG_VERSION, CONFIG_VERSION)
                    .apply();
        }
        if (saved == null || saved.trim().isEmpty()) saved = DEFAULT_EXTERNAL_URL;
        String initialUrl = normalizeUrl(saved);
        if (initialUrl != null) {
            connectAndOpen(initialUrl);
        } else {
            showSetup("");
        }
        checkForUpdate();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (downloadReceiver != null) {
            try { unregisterReceiver(downloadReceiver); } catch (Exception ignored) {}
        }
        if (web != null) {
            try {
                web.stopLoading();
                web.destroy();
            } catch (Exception ignored) {}
            web = null;
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (waitingInstallPermission) {
            waitingInstallPermission = false;
            String pending = updatePrefs().getString(KEY_PENDING_APK, "");
            if (!pending.isEmpty() && canInstallUnknownApps()) {
                installPendingApk();
            }
        }
    }

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private SharedPreferences updatePrefs() {
        return getSharedPreferences(UPDATE_PREFS, MODE_PRIVATE);
    }

    private int dp(float v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }

    private TextView makeText(String text, float size, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(size);
        t.setTextColor(color);
        if (bold) t.getPaint().setFakeBoldText(true);
        t.setLineSpacing(dp(3), 1.15f);
        return t;
    }

    private Button makeButton(String text, int bg, int fg, float size) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(size);
        b.setTextColor(fg);
        b.setBackgroundColor(bg);
        b.setAllCaps(false);
        b.setPadding(dp(18), dp(13), dp(18), dp(13));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        b.setLayoutParams(lp);
        return b;
    }

    private void showSetup(String message) {
        scanning = false;
        currentUrl = null;
        errorView = null;

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.parseColor("#0a0d13"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(26), dp(34), dp(26), dp(28));
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        scroll.addView(root, new ScrollView.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView logo = makeText("MALIVE", 34, Color.parseColor("#f0d9a8"), true);
        logo.setGravity(Gravity.CENTER);
        root.addView(logo);

        TextView sub = makeText("外网/蒲公英连接 · 手机变电脑麦克风", 14, Color.parseColor("#9aa4b2"), false);
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, dp(8), 0, dp(24));
        root.addView(sub);

        Button scan = makeButton("扫码添加外网电脑", Color.parseColor("#d3a766"), Color.BLACK, 19);
        scan.setOnClickListener(v -> startScanner());
        root.addView(scan);

        TextView or = makeText("— 或手动输入蒲公英/公网地址 —", 13, Color.parseColor("#697486"), false);
        or.setGravity(Gravity.CENTER);
        or.setPadding(0, dp(24), 0, dp(10));
        root.addView(or);

        urlEdit = new EditText(this);
        urlEdit.setHint("例如 172.16.1.204:8443");
        urlEdit.setSingleLine(true);
        urlEdit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        urlEdit.setTextColor(Color.parseColor("#e9e4d8"));
        urlEdit.setHintTextColor(Color.parseColor("#667080"));
        urlEdit.setBackgroundColor(Color.parseColor("#141a24"));
        urlEdit.setPadding(dp(16), dp(14), dp(16), dp(14));
        String saved = prefs().getString(KEY_URL, DEFAULT_EXTERNAL_URL);
        if (saved == null || saved.isEmpty()) saved = DEFAULT_EXTERNAL_URL;
        urlEdit.setText(saved.replace("https://", "").replace("http://", ""));
        root.addView(urlEdit, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        Button connect = makeButton("连接电脑", Color.parseColor("#243044"),
                Color.parseColor("#f0d9a8"), 16);
        connect.setOnClickListener(v -> connectManual());
        root.addView(connect);

        setupMsg = makeText(message == null ? "" : message, 13, Color.parseColor("#e08b8b"), false);
        setupMsg.setPadding(0, dp(14), 0, 0);
        setupMsg.setGravity(Gravity.CENTER);
        root.addView(setupMsg);

        TextView tips = makeText(
                "外网连接前请确认：\n" +
                "1. 电脑端 MALIVE 已打开，新版看门狗会在服务异常时自动恢复；\n" +
                "2. 手机蒲公英已登录同一账号、显示已连接，并允许 VPN 权限；\n" +
                "3. 地址使用蒲公英 IP 或公网域名，不能把 192.168 开头的家用内网地址用于手机流量。",
                12.5f, Color.parseColor("#7f8a9b"), false);
        tips.setPadding(0, dp(24), 0, 0);
        root.addView(tips);

        setupView = scroll;
        setContentView(setupView);
    }

    private void connectManual() {
        String raw = urlEdit == null ? "" : urlEdit.getText().toString().trim();
        String url = normalizeUrl(raw);
        if (url == null) {
            if (setupMsg != null) setupMsg.setText("请输入外网地址，例如 172.16.1.204:8443");
            return;
        }
        prefs().edit()
                .putString(KEY_URL, url)
                .putInt(KEY_CONFIG_VERSION, CONFIG_VERSION)
                .apply();
        connectAndOpen(url);
    }

    private boolean isObsoleteLanUrl(String raw) {
        String url = normalizeUrl(raw);
        if (url == null) return false;
        String host = Uri.parse(url).getHost();
        if (host == null || EXTERNAL_HOST.equals(host)) return false;
        // 旧版本默认写入的是家用 Wi-Fi 私网地址；手机流量下不可达，升级后迁移到外网组网地址。
        return host.startsWith("192.168.");
    }

    private String normalizeUrl(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        if (s.isEmpty()) return null;
        if (!s.matches("(?i)^[a-z][a-z0-9+.-]*://.*")) s = "https://" + s;
        Uri u = Uri.parse(s);
        if (u.getHost() == null || u.getHost().isEmpty()) return null;
        if (u.getPort() <= 0 && "https".equalsIgnoreCase(u.getScheme())) {
            s = s + ":8443";
        }
        String path = u.getPath();
        if (path == null || path.isEmpty() || path.equals("/")) {
            if (!s.endsWith("/")) s = s + "/";
        }
        return s;
    }

    private void startScanner() {
        if (checkSelfPermission(android.Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.CAMERA}, REQ_CAMERA);
            return;
        }
        scanning = true;
        errorView = null;
        if (web == null) createWeb();
        web.removeJavascriptInterface("MaliveNative");
        web.addJavascriptInterface(new ScannerBridge(), "MaliveNative");
        setContentView(web);
        web.loadUrl("file:///android_asset/scan.html");
    }

    private void createWeb() {
        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0a0d13"));
        web.getSettings().setJavaScriptEnabled(true);
        web.getSettings().setDomStorageEnabled(true);
        web.getSettings().setMediaPlaybackRequiresUserGesture(false);
        web.getSettings().setAllowFileAccess(true);
        web.getSettings().setAllowContentAccess(true);
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onPermissionRequest(final PermissionRequest request) {
                runOnUiThread(() -> {
                    try { request.grant(request.getResources()); } catch (Exception ignored) {}
                });
            }
        });
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return false;
            }

            @Override
            public void onReceivedSslError(WebView view, SslErrorHandler handler, SslError error) {
                // MALIVE 电脑端使用自签名证书；只放行当前用户明确选择/扫码进入的同一主机。
                String failingUrl = error != null ? String.valueOf(error.getUrl()) : "";
                String failHost = Uri.parse(failingUrl).getHost();
                String currentHost = currentUrl == null ? null : Uri.parse(currentUrl).getHost();
                if (failHost != null && failHost.equals(currentHost)) {
                    handler.proceed();
                } else {
                    handler.cancel();
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                super.onReceivedError(view, request, error);
                if (request != null && request.isForMainFrame()) {
                    Uri failing = request.getUrl();
                    String url = failing == null ? currentUrl : failing.toString();
                    String desc = error == null ? "连接失败" : String.valueOf(error.getDescription());
                    showConnectError(url, desc);
                }
            }
        });
    }

    private void showWeb(String url) {
        scanning = false;
        checking = false;
        errorView = null;
        currentUrl = url;
        if (web == null) createWeb();
        try {
            web.clearCache(true);
            web.clearView();
        } catch (Exception ignored) {}
        setContentView(web);
        web.loadUrl(url);
        ensureMicPermission();
    }

    private void connectAndOpen(final String url) {
        if (url == null) {
            showSetup("");
            return;
        }
        final int seq = ++connectSeq;
        checking = true;
        currentUrl = url;
        showConnecting(url, "正在检测端口和电脑服务，请稍候…");

        new Thread(() -> {
            Uri u = Uri.parse(url);
            String host = u.getHost();
            int port = u.getPort() > 0 ? u.getPort() : DEFAULT_PORT;
            String phoneNetwork = vpnSummary();
            try {
                if (host == null || host.isEmpty()) {
                    throw new IllegalArgumentException("地址中没有电脑 IP 或域名");
                }

                try (Socket socket = new Socket()) {
                    socket.connect(new InetSocketAddress(host, port), 4500);
                } catch (Exception e) {
                    String hint;
                    if (host.startsWith("172.") || host.startsWith("10.") || host.startsWith("100.")) {
                        hint = "手机到电脑的虚拟组网地址不通。请先打开手机蒲公英，确认显示“已连接”，"
                                + "并确认手机和电脑登录同一账号、加入同一组网。";
                    } else {
                        hint = "无法连接电脑端口。请确认电脑端 MALIVE 正在运行、防火墙允许 " + port
                                + "，或公网端口映射/中继已经配置。";
                    }
                    finishWithError(seq, url, "① 网络端口连接失败\n" + hint
                            + "\n\n手机网卡：" + phoneNetwork
                            + "\n底层信息：" + safeError(e));
                    return;
                }

                String tray;
                try {
                    tray = probeTrayApi(url);
                } catch (Exception e) {
                    finishWithError(seq, url, "② 端口已连通，但 MALIVE 服务响应异常\n"
                            + "请在电脑上重启 MALIVE 服务后再试。\n\n底层信息：" + safeError(e));
                    return;
                }

                if (tray == null || !tray.contains("\"network_mode\"")) {
                    finishWithError(seq, url, "③ 电脑已响应，但返回内容不是 MALIVE 状态接口\n"
                            + "请确认端口没有被其他程序占用，或重新扫描电脑端最新二维码。");
                    return;
                }

                ui.post(() -> {
                    if (seq != connectSeq || isFinishing()) return;
                    checking = false;
                    showWeb(url);
                    Toast.makeText(this, "已连接电脑", Toast.LENGTH_SHORT).show();
                });
            } catch (Exception e) {
                finishWithError(seq, url, "连接检测异常：" + safeError(e));
            }
        }).start();
    }

    private void finishWithError(final int seq, final String url, final String detail) {
        ui.post(() -> {
            if (seq != connectSeq || isFinishing()) return;
            checking = false;
            showConnectError(url, detail);
        });
    }

    private String probeTrayApi(String pageUrl) throws Exception {
        URL api = new URL(pageUrl + "api/tray");
        HttpURLConnection conn = (HttpURLConnection) api.openConnection();
        try {
            if (conn instanceof HttpsURLConnection) {
                SSLContext sc = SSLContext.getInstance("TLS");
                sc.init(null, new TrustManager[]{new X509TrustManager() {
                    @Override public void checkClientTrusted(X509Certificate[] chain, String authType) {}
                    @Override public void checkServerTrusted(X509Certificate[] chain, String authType) {}
                    @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
                }}, new SecureRandom());
                HttpsURLConnection https = (HttpsURLConnection) conn;
                https.setSSLSocketFactory(sc.getSocketFactory());
                https.setHostnameVerifier((hostname, session) -> true);
            }
            conn.setConnectTimeout(5000);
            conn.setReadTimeout(5000);
            conn.setRequestMethod("GET");
            conn.setRequestProperty("Cache-Control", "no-cache");
            int code = conn.getResponseCode();
            if (code != 200) throw new Exception("HTTP " + code);
            return readAll(conn.getInputStream());
        } finally {
            conn.disconnect();
        }
    }

    private void requestPcRestart(final String pageUrl, final Button button) {
        if (pageUrl == null) {
            showSetup("");
            return;
        }
        button.setEnabled(false);
        button.setText("正在通知电脑重启…");
        new Thread(() -> {
            int code = -1;
            String error = "";
            HttpURLConnection conn = null;
            try {
                Uri u = Uri.parse(pageUrl);
                int port = u.getPort() > 0 ? u.getPort() : DEFAULT_PORT;
                URL api = new URL(u.getScheme() + "://" + u.getHost() + ":" + port
                        + "/api/control/restart");
                conn = (HttpURLConnection) api.openConnection();
                if (conn instanceof HttpsURLConnection) {
                    SSLContext sc = SSLContext.getInstance("TLS");
                    sc.init(null, new TrustManager[]{new X509TrustManager() {
                        @Override public void checkClientTrusted(X509Certificate[] chain, String authType) {}
                        @Override public void checkServerTrusted(X509Certificate[] chain, String authType) {}
                        @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
                    }}, new SecureRandom());
                    HttpsURLConnection https = (HttpsURLConnection) conn;
                    https.setSSLSocketFactory(sc.getSocketFactory());
                    https.setHostnameVerifier((hostname, session) -> true);
                }
                conn.setConnectTimeout(5000);
                conn.setReadTimeout(5000);
                conn.setRequestMethod("POST");
                conn.setRequestProperty("X-MALIVE-Control", "restart");
                conn.setRequestProperty("Cache-Control", "no-store");
                conn.setDoOutput(true);
                conn.getOutputStream().close();
                code = conn.getResponseCode();
            } catch (Exception e) {
                error = safeError(e);
            } finally {
                if (conn != null) conn.disconnect();
            }

            final int resultCode = code;
            final String resultError = error;
            ui.post(() -> {
                if (isFinishing()) return;
                if (resultCode == 200) {
                    button.setText("已通知重启，约 10～30 秒恢复");
                    Toast.makeText(this, "电脑服务正在重启，稍后点“刷新并重新连接”", Toast.LENGTH_LONG).show();
                } else {
                    button.setEnabled(true);
                    button.setText("通知失败，点此重试");
                    Toast.makeText(this,
                            "无法通知电脑（" + (resultError.isEmpty() ? ("HTTP " + resultCode) : resultError)
                                    + "）。请在电脑右下角托盘重启服务。",
                            Toast.LENGTH_LONG).show();
                }
            });
        }).start();
    }

    private String vpnSummary() {
        StringBuilder sb = new StringBuilder();
        try {
            Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
            int count = 0;
            while (interfaces != null && interfaces.hasMoreElements() && count < 6) {
                NetworkInterface ni = interfaces.nextElement();
                if (!ni.isUp() || ni.isLoopback()) continue;
                String name = ni.getName() == null ? "iface" : ni.getName();
                Enumeration<InetAddress> addrs = ni.getInetAddresses();
                while (addrs.hasMoreElements()) {
                    InetAddress addr = addrs.nextElement();
                    String ip = addr.getHostAddress();
                    if (ip == null || ip.contains(":")) continue;
                    if (sb.length() > 0) sb.append("；");
                    sb.append(name).append('=').append(ip);
                    count++;
                }
            }
        } catch (Exception e) {
            return "无法读取本机网卡状态";
        }
        String value = sb.length() == 0 ? "未读取到 IPv4 地址" : sb.toString();
        boolean likelyVpn = value.matches("(?is).*(tun|tap|pgy|oray|vpn|172\\.(1[6-9]|2[0-9]|3[01])\\.).*");
        return value + (likelyVpn ? "（发现 VPN/虚拟网段）" : "（未发现蒲公英虚拟网卡或 172 网段）");
    }

    private String safeError(Exception e) {
        String m = e.getMessage();
        return m == null || m.trim().isEmpty() ? e.getClass().getSimpleName() : m;
    }

    private void showConnecting(final String url, String status) {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#0a0d13"));
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(28), dp(48), dp(28), dp(28));
        scroll.addView(root);

        root.addView(makeText("正在连接电脑", 25, Color.parseColor("#f0d9a8"), true));
        TextView addr = makeText(url == null ? "" : url, 13, Color.parseColor("#8a94a6"), false);
        addr.setPadding(0, dp(10), 0, dp(22));
        root.addView(addr);
        TextView state = makeText(status, 15, Color.parseColor("#c4cbd6"), false);
        root.addView(state);
        TextView tip = makeText("如果手机刚打开蒲公英，首次组网可能需要 10～30 秒。", 13,
                Color.parseColor("#7f8a9b"), false);
        tip.setPadding(0, dp(18), 0, 0);
        root.addView(tip);

        errorView = scroll;
        setContentView(errorView);
    }

    private void showConnectError(final String url, String detail) {
        if (scanning || isFinishing()) return;

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#0a0d13"));
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(28), dp(38), dp(28), dp(28));
        scroll.addView(root);

        root.addView(makeText("连不上电脑", 25, Color.parseColor("#f0d9a8"), true));

        TextView addr = makeText(url == null ? "" : url, 13, Color.parseColor("#8a94a6"), false);
        addr.setPadding(0, dp(10), 0, dp(14));
        root.addView(addr);

        TextView msg = makeText(
                (detail == null ? "连接超时" : detail) + "\n\n" +
                "请按顺序处理：\n" +
                "1. 打开手机蒲公英，确认已连接、VPN 授权已允许，并保持后台运行；\n" +
                "2. 确认手机和电脑蒲公英登录同一账号、属于同一组网；\n" +
                "3. 外网地址使用蒲公英 IP 或公网域名，当前内置地址是 " + EXTERNAL_HOST + "；\n" +
                "4. 如果地址是 192.168 开头，手机使用流量时无法直达，请重新扫外网二维码；\n" +
                "5. 电脑端 MALIVE 看门狗会自动恢复服务，防火墙需允许 8443 端口。",
                13.5f, Color.parseColor("#c4cbd6"), false);
        root.addView(msg);

        if (canOpenPgyClient()) {
            Button pgy = makeButton("打开蒲公英检查连接", Color.parseColor("#1b2a24"),
                    Color.parseColor("#9fe0b8"), 15);
            pgy.setOnClickListener(v -> openPgyClient());
            root.addView(pgy);
        }

        Button retry = makeButton("刷新并重新连接", Color.parseColor("#d3a766"), Color.BLACK, 17);
        retry.setOnClickListener(v -> {
            retry.setEnabled(false);
            retry.setText("正在重新检测…");
            if (url != null) connectAndOpen(url);
            else showSetup("");
        });
        root.addView(retry);

        Button restartPc = makeButton("通知电脑重启服务", Color.parseColor("#1b2a24"),
                Color.parseColor("#9fe0b8"), 15);
        restartPc.setOnClickListener(v -> requestPcRestart(url, restartPc));
        root.addView(restartPc);

        Button edit = makeButton("修改外网地址 / 重新扫码", Color.parseColor("#243044"),
                Color.parseColor("#f0d9a8"), 15);
        edit.setOnClickListener(v -> showSetup(""));
        root.addView(edit);

        errorView = scroll;
        setContentView(errorView);
    }

    private Intent pgyLaunchIntent() {
        PackageManager pm = getPackageManager();
        String[] packages = new String[]{
                "com.oray.pgy.ent",
                "com.oray.pgyvisitor",
                "com.oray.pgy",
                "com.oray.pgyvpn"
        };
        for (String pkg : packages) {
            try {
                Intent intent = pm.getLaunchIntentForPackage(pkg);
                if (intent != null) return intent;
            } catch (Exception ignored) {}
        }
        return null;
    }

    private boolean canOpenPgyClient() {
        return pgyLaunchIntent() != null;
    }

    private void openPgyClient() {
        Intent intent = pgyLaunchIntent();
        if (intent != null) {
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(intent);
        } else {
            Toast.makeText(this, "未找到蒲公英客户端，请先打开蒲公英连接后返回 MALIVE",
                    Toast.LENGTH_LONG).show();
        }
    }

    private void ensureMicPermission() {
        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO}, REQ_MIC);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        boolean granted = grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED;
        if (requestCode == REQ_CAMERA) {
            if (granted) startScanner();
            else showSetup("需要允许相机权限才能扫码；也可以手动输入电脑地址。");
        } else if (requestCode == REQ_MIC && !granted) {
            Toast.makeText(this, "未允许麦克风权限，语音可能无法传输", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    public void onBackPressed() {
        if (setupView != null || errorView != null || web == null) {
            super.onBackPressed();
            return;
        }
        if (web.canGoBack()) web.goBack();
        else showSetup("");
    }

    private String firstJsonString(JSONObject o, String... keys) {
        for (String key : keys) {
            String value = o.optString(key, "");
            if (value != null && !value.trim().isEmpty() && !"null".equals(value)) {
                return value.trim();
            }
        }
        return "";
    }

    private String parseQr(String raw) {
        if (raw == null) return null;
        String text = raw.trim();
        try {
            if (text.startsWith("{")) {
                JSONObject o = new JSONObject(text);
                String direct = firstJsonString(o, "external_url", "externalUrl", "public_url", "url");
                if (!direct.isEmpty()) return normalizeUrl(direct);
                String ip = firstJsonString(o, "external_ip", "externalIp", "pgy_ip", "pgyIp",
                        "public_ip", "publicIp", "ip", "host");
                int port = o.optInt("port", DEFAULT_PORT);
                if (!ip.isEmpty()) return normalizeUrl("https://" + ip + ":" + port + "/");
            }
        } catch (Exception ignored) {}

        String normalized = normalizeUrl(text);
        if (normalized != null) return normalized;

        Matcher m = HOST_PORT.matcher(text);
        if (m.matches()) {
            String host = m.group(1);
            String port = m.group(2);
            return "https://" + host + ":" + (port == null ? "8443" : port) + "/";
        }
        return null;
    }

    private class ScannerBridge {
        @JavascriptInterface
        public void onQr(final String value) {
            ui.post(() -> {
                if (!scanning) return;
                String url = parseQr(value);
                if (url == null) {
                    Toast.makeText(MainActivity.this, "不是有效的电脑二维码", Toast.LENGTH_SHORT).show();
                    if (web != null) web.loadUrl("javascript:restart && restart()");
                    return;
                }
                prefs().edit().putString(KEY_URL, url).apply();
                connectAndOpen(url);
            });
        }

        @JavascriptInterface
        public void cancel() {
            ui.post(() -> showSetup(""));
        }

        @JavascriptInterface
        public void onCameraError(final String message) {
            ui.post(() -> showSetup("相机启动失败：" + message + "。可改用手动输入地址。"));
        }
    }

    private String currentVersion() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception e) {
            return "0.0.0";
        }
    }

    private void checkForUpdate() {
        new Thread(() -> {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(RELEASE_API).openConnection();
                conn.setConnectTimeout(5000);
                conn.setReadTimeout(5000);
                conn.setRequestMethod("GET");
                conn.setRequestProperty("Accept", "application/vnd.github+json");
                conn.setRequestProperty("User-Agent", "MALIVE-Android");
                if (conn.getResponseCode() != 200) return;
                String body = readAll(conn.getInputStream());
                JSONObject json = new JSONObject(body);
                String remote = json.optString("tag_name", "").replaceFirst("^[vV]", "");
                String apkUrl = findApkAsset(json.optJSONArray("assets"));
                String notes = json.optString("body", "");
                if (apkUrl != null && isNewer(remote, currentVersion())) {
                    ui.post(() -> showUpdateDialog(remote, apkUrl, notes));
                }
            } catch (Exception ignored) {
                // 更新检查失败不能影响正常连接使用。
            } finally {
                if (conn != null) conn.disconnect();
            }
        }).start();
    }

    private String readAll(InputStream in) throws Exception {
        StringBuilder sb = new StringBuilder();
        try (BufferedReader r = new BufferedReader(new InputStreamReader(in, "UTF-8"))) {
            String line;
            while ((line = r.readLine()) != null) sb.append(line);
        }
        return sb.toString();
    }

    private String findApkAsset(JSONArray assets) {
        if (assets == null) return null;
        String fallback = null;
        for (int i = 0; i < assets.length(); i++) {
            try {
                JSONObject a = assets.getJSONObject(i);
                String name = a.optString("name", "").toLowerCase();
                String url = a.optString("browser_download_url", "");
                if (name.endsWith(".apk") && url.startsWith("https://")) {
                    if (name.contains("malive-android")) return url;
                    if (fallback == null) fallback = url;
                }
            } catch (Exception ignored) {}
        }
        return fallback;
    }

    private boolean isNewer(String remote, String current) {
        try {
            String[] a = remote.split("[^0-9]+");
            String[] b = current.split("[^0-9]+");
            int n = Math.max(a.length, b.length);
            for (int i = 0; i < n; i++) {
                int x = i < a.length && !a[i].isEmpty() ? Integer.parseInt(a[i]) : 0;
                int y = i < b.length && !b[i].isEmpty() ? Integer.parseInt(b[i]) : 0;
                if (x != y) return x > y;
            }
        } catch (Exception ignored) {}
        return false;
    }

    private void showUpdateDialog(final String version, final String url, String notes) {
        if (isFinishing()) return;
        String message = "新版本 " + version + " 已发布。\n点击“立即更新”后会下载安装包，下载完成请按系统提示确认安装。";
        if (notes != null && !notes.trim().isEmpty()) {
            String clean = notes.trim();
            if (clean.length() > 260) clean = clean.substring(0, 260) + "…";
            message += "\n\n" + clean;
        }
        new AlertDialog.Builder(this)
                .setTitle("发现 MALIVE 新版本")
                .setMessage(message)
                .setPositiveButton("立即更新", (d, w) -> startApkDownload(url, version))
                .setNegativeButton("以后再说", null)
                .show();
    }

    private void startApkDownload(String url, String version) {
        try {
            DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
            req.setTitle("MALIVE Android " + version);
            req.setDescription("正在下载更新包");
            req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            req.setAllowedOverRoaming(true);
            req.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS,
                    "MALIVE-Android-" + version + ".apk");
            DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
            downloadId = dm.enqueue(req);
            updatePrefs().edit()
                    .putLong(KEY_DOWNLOAD_ID, downloadId)
                    .remove(KEY_PENDING_APK)
                    .apply();
            Toast.makeText(this, "开始下载，完成后会自动弹出安装", Toast.LENGTH_LONG).show();
        } catch (Exception e) {
            Toast.makeText(this, "无法启动下载，改为打开浏览器下载", Toast.LENGTH_LONG).show();
            openBrowser(url);
        }
    }

    private void openBrowser(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        } catch (Exception ignored) {}
    }

    private void registerDownloadReceiver() {
        downloadReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                if (!DownloadManager.ACTION_DOWNLOAD_COMPLETE.equals(intent.getAction())) return;
                long id = intent.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1);
                long savedId = updatePrefs().getLong(KEY_DOWNLOAD_ID, -1);
                if (id != downloadId && id != savedId) return;

                DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
                DownloadManager.Query q = new DownloadManager.Query().setFilterById(id);
                try (android.database.Cursor c = dm.query(q)) {
                    if (c != null && c.moveToFirst()) {
                        int status = c.getInt(c.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS));
                        if (status == DownloadManager.STATUS_SUCCESSFUL) {
                            Uri uri = dm.getUriForDownloadedFile(id);
                            if (uri != null) {
                                updatePrefs().edit().putString(KEY_PENDING_APK, uri.toString()).apply();
                                installPendingApk();
                            }
                        } else {
                            Toast.makeText(MainActivity.this, "下载未完成，请稍后重试", Toast.LENGTH_LONG).show();
                        }
                    }
                } catch (Exception e) {
                    Toast.makeText(MainActivity.this, "下载完成，但无法调起安装：" + e.getMessage(),
                            Toast.LENGTH_LONG).show();
                }
            }
        };
        IntentFilter filter = new IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(downloadReceiver, filter, Context.RECEIVER_EXPORTED);
        } else {
            registerReceiver(downloadReceiver, filter);
        }
    }

    private boolean canInstallUnknownApps() {
        return Build.VERSION.SDK_INT < 26 || getPackageManager().canRequestPackageInstalls();
    }

    private void installPendingApk() {
        String uriString = updatePrefs().getString(KEY_PENDING_APK, "");
        if (uriString == null || uriString.isEmpty()) return;
        if (!canInstallUnknownApps()) {
            waitingInstallPermission = true;
            try {
                Intent settings = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName()));
                settings.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(settings);
                Toast.makeText(this, "请先允许安装未知应用，返回后会继续安装", Toast.LENGTH_LONG).show();
            } catch (Exception e) {
                Toast.makeText(this, "请在系统设置中允许安装未知应用", Toast.LENGTH_LONG).show();
            }
            return;
        }
        try {
            Intent install = new Intent(Intent.ACTION_VIEW);
            install.setDataAndType(Uri.parse(uriString), "application/vnd.android.package-archive");
            install.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_GRANT_READ_URI_PERMISSION);
            startActivity(install);
            updatePrefs().edit().remove(KEY_PENDING_APK).apply();
        } catch (Exception e) {
            Toast.makeText(this, "无法打开安装包，请从通知栏点击下载完成的文件", Toast.LENGTH_LONG).show();
        }
    }
}
