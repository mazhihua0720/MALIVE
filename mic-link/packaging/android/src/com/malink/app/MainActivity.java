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
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URL;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class MainActivity extends Activity {
    private static final int REQ_CAMERA = 101;
    private static final int REQ_MIC = 102;
    private static final String PREFS = "malink";
    private static final String KEY_URL = "server_url";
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

        String saved = prefs().getString(KEY_URL, "");
        if (saved != null && !saved.trim().isEmpty()) {
            showWeb(normalizeUrl(saved));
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

        TextView sub = makeText("手机变电脑的无线麦克风", 14, Color.parseColor("#9aa4b2"), false);
        sub.setGravity(Gravity.CENTER);
        sub.setPadding(0, dp(8), 0, dp(24));
        root.addView(sub);

        Button scan = makeButton("扫码添加电脑", Color.parseColor("#d3a766"), Color.BLACK, 19);
        scan.setOnClickListener(v -> startScanner());
        root.addView(scan);

        TextView or = makeText("— 或手动输入电脑地址 —", 13, Color.parseColor("#697486"), false);
        or.setGravity(Gravity.CENTER);
        or.setPadding(0, dp(24), 0, dp(10));
        root.addView(or);

        urlEdit = new EditText(this);
        urlEdit.setHint("例如 192.168.1.10:8443");
        urlEdit.setSingleLine(true);
        urlEdit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        urlEdit.setTextColor(Color.parseColor("#e9e4d8"));
        urlEdit.setHintTextColor(Color.parseColor("#667080"));
        urlEdit.setBackgroundColor(Color.parseColor("#141a24"));
        urlEdit.setPadding(dp(16), dp(14), dp(16), dp(14));
        String saved = prefs().getString(KEY_URL, "");
        if (saved != null && !saved.isEmpty()) {
            urlEdit.setText(saved.replace("https://", "").replace("http://", ""));
        }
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
                "连接前请确认：\n" +
                "1. 电脑端 MALIVE 已打开，并停留在二维码页面；\n" +
                "2. 手机和电脑连同一个路由器/Wi-Fi；\n" +
                "3. 若使用蒲公英等异地组网，手机也要加入同一网络，并输入组网 IP。",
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
            if (setupMsg != null) setupMsg.setText("请输入电脑地址，例如 192.168.1.10:8443");
            return;
        }
        prefs().edit().putString(KEY_URL, url).apply();
        showWeb(url);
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
        errorView = null;
        currentUrl = url;
        if (web == null) createWeb();
        setContentView(web);
        web.loadUrl(url);
        ensureMicPermission();
        preflight(url);
    }

    private void preflight(final String url) {
        final Uri u = Uri.parse(url);
        final String host = u.getHost();
        final int port = u.getPort() > 0 ? u.getPort() : 443;
        if (host == null) return;
        new Thread(() -> {
            boolean reachable = false;
            try (Socket socket = new Socket()) {
                socket.connect(new InetSocketAddress(host, port), 3000);
                reachable = true;
            } catch (Exception ignored) {}
            if (!reachable) {
                ui.post(() -> {
                    if (!scanning && url.equals(currentUrl) && errorView == null) {
                        showConnectError(url, "连接超时：手机暂时找不到电脑服务");
                    }
                });
            }
        }).start();
    }

    private void showConnectError(final String url, String detail) {
        if (scanning || isFinishing()) return;

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#0a0d13"));
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(28), dp(42), dp(28), dp(28));
        scroll.addView(root);

        root.addView(makeText("连不上电脑", 25, Color.parseColor("#f0d9a8"), true));

        TextView addr = makeText(url == null ? "" : url, 13, Color.parseColor("#8a94a6"), false);
        addr.setPadding(0, dp(10), 0, dp(16));
        root.addView(addr);

        TextView msg = makeText(
                "请按下面顺序检查：\n\n" +
                "1. 电脑端 MALIVE 仍在运行，二维码页面没有关闭；\n" +
                "2. 手机 Wi-Fi 和电脑是同一个路由器，不要只使用 5G 流量；\n" +
                "3. 如果路由器开启了“AP 隔离/访客网络”，请关闭，或让手机连接主 Wi-Fi；\n" +
                "4. 如果使用蒲公英/异地组网，手机要加入同一个组网，并改用蒲公英 IP；\n" +
                "5. 电脑防火墙首次弹窗时选择“允许访问”。\n\n" +
                "底层错误：" + (detail == null ? "TIMEOUT" : detail),
                14, Color.parseColor("#c4cbd6"), false);
        root.addView(msg);

        Button retry = makeButton("重新连接", Color.parseColor("#d3a766"), Color.BLACK, 17);
        retry.setOnClickListener(v -> {
            if (url != null) showWeb(url);
            else showSetup("");
        });
        root.addView(retry);

        Button edit = makeButton("返回修改地址 / 重新扫码", Color.parseColor("#243044"),
                Color.parseColor("#f0d9a8"), 15);
        edit.setOnClickListener(v -> showSetup(""));
        root.addView(edit);

        errorView = scroll;
        setContentView(errorView);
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

    private String parseQr(String raw) {
        if (raw == null) return null;
        String text = raw.trim();
        try {
            if (text.startsWith("{")) {
                JSONObject o = new JSONObject(text);
                String direct = o.optString("url", "");
                if (!direct.isEmpty()) return normalizeUrl(direct);
                String ip = o.optString("ip", o.optString("host", ""));
                int port = o.optInt("port", 8443);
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
                showWeb(url);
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
