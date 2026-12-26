# Malink Android 呼叫端（APK）

- 形态：原生 WebView 壳 + 原生配置页，无第三方依赖，APK 约 70KB（不打包浏览器内核，用手机系统 WebView）。
- 源码：`AndroidManifest.xml`、`src/com/malink/app/MainActivity.java`、`res/mipmap-*/ic_launcher.png`
- 构建：`powershell -ExecutionPolicy Bypass -File build_android.ps1`
  - 依赖 JDK 17 + Android SDK（`platforms;android-34`、`build-tools;34.0.0`），不依赖 Gradle / Android Studio。
  - 流程：aapt2 compile → aapt2 link → javac → d8 → 写入 classes.dex → zipalign → apksigner 签名。
  - 签名密钥：`keystore/malink.keystore`（alias `malink`，store/key 口令 `malink2026`）。
    **同一 App 升级必须用同一把钥匙**，请保留此 keystore。
  - 产物：`build_apps/android/Malink-Android-2.3.0.apk`
- 功能：
  - 首次启动填电脑地址（`192.168.16.100:8443`，可只填 IP，自动补 `https://` 和 `:8443`）；之后记住。
  - 页面里点底部 ＋ 可扫码（相机）或填 IP 切换多台电脑。
  - WebView 放行电脑端自签证书（`onReceivedSslError → proceed`）。
  - `onPermissionRequest` 授予麦克风/相机（Android 6+ 运行时权限）。
  - 根页面按返回键 → 回到配置页可改电脑地址；再次返回退出。
- 要求：Android 7.0（API 24）及以上；手机与电脑同一 Wi‑Fi。
- 未做实机安装测试（本机无 Android 设备/模拟器），只完成编译+签名+apksigner 校验。