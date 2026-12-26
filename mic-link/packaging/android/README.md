# MALIVE Android 呼叫端（APK）

- 形态：原生 WebView 壳 + 原生添加页，使用手机系统 WebView，不打包浏览器内核。
- 源码：`AndroidManifest.xml`、`src/com/malink/app/MainActivity.java`、`assets/scan.html`、`assets/jsqr.js`、`res/mipmap-*/ic_launcher.png`
- 构建：`powershell -ExecutionPolicy Bypass -File build_android.ps1`
  - 依赖 JDK 17 + Android SDK（`platforms;android-34`、`build-tools;34.0.0`），不依赖 Gradle / Android Studio。
  - 流程：aapt2 compile → aapt2 link（含 `assets/`）→ javac → d8 → 写入 classes.dex → zipalign → apksigner 签名。
  - 签名密钥：`keystore/malink.keystore`（alias `malink`，口令只保存在本机/安全注入，不提交公开仓库）。
    **同一 App 升级必须用同一把钥匙**，请保留此 keystore。
  - 产物：`build_apps/android/MALIVE-Android-<version>.apk`
- 首次添加电脑：
  1. 首屏最上方是主按钮「扫码添加电脑」，授权相机后扫描电脑托盘二维码。
  2. 相机不可用或扫码失败时，在下方手动输入 `IP:端口`（例如 `192.168.16.100:8443`，可只填 IP，自动补 `https://` 和 `:8443`）。
  3. 扫码结果同时兼容电脑端 JSON 二维码、`https://IP:端口/` 和纯 `IP:端口`。
  4. 进入主页面后，仍可点底部 ＋ 添加或切换多台电脑。
- WebView 放行电脑端自签证书（仅用于用户自己添加的电脑地址），并处理麦克风/相机运行时权限。
- 根页面按返回键 → 回到添加页；扫码页按返回键 → 返回添加页。
- 要求：Android 7.0（API 24）及以上；手机与电脑网络可达（同一 Wi‑Fi，或已组网/端口可达）。
- 当前验证：已完成编译、dex、对齐、签名、版本号、APK 内 `assets/scan.html` 与 `assets/jsqr.js` 打包检查；尚未在真实 Android 手机上完成相机扫码和麦克风链路验收。
