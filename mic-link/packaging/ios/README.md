# 苹果端说明（macOS 接收端 + iOS 呼叫端）

> 本仓库的 Windows 开发机上**不能编译/签名** macOS 与 iOS 程序（苹果工具链只在 Mac 上）。
> 所以苹果端交付的是**完整工程 + 一键脚本 + GitHub Actions 工作流**：
> 有 Mac 可本机 1 条命令出包；没 Mac 就在 GitHub Actions 里跑（.github/workflows/build-apps.yml）。

## 一、macOS 接收端（Mac 当接收电脑）

1. 装虚拟声卡：`brew install blackhole-2ch`（或官网下载 BlackHole 2ch 安装包）。
   AI 软件里麦克风选 **BlackHole 2ch**。Malink 会自动识别设备名含 BlackHole / Loopback Audio / Soundflower 的输出端。
2. 在 Mac 上打包：
   ```bash
   bash mic-link/packaging/macos/build_mac.sh
   ```
   产物：`build_apps/macos/Malink-macOS-2.3.0.zip`（内含 Malink.app）。
3. 首次打开：右键 Malink.app → 打开（或在终端执行 `xattr -dr com.apple.quarantine Malink.app`）。
   托盘出现金色麦克风，左键点开本机二维码，手机 APP 扫码即可。
4. 首次运行 mac 会弹防火墙"是否允许传入连接"→ 允许。

> 说明：macOS 端逻辑与 Windows 端同一套 server.py / malink_tray.py（已做冻结模式与设备名适配），
> 但**未在真实 Mac 上实测**，属"工程与脚本已备齐，待 Mac 环境跑通"状态。

## 二、iOS 呼叫端（iPhone 当无线麦克风）

工程：`packaging/ios/`（Swift，WKWebView 承载电脑端手机页面 + 原生配置页 + 自签证书放行 + 麦克风/相机权限）。

### 方式 A：有 Mac + Xcode（推荐）
1. `brew install xcodegen`
2. `cd mic-link/packaging/ios && xcodegen generate && open Malink.xcodeproj`
3. Xcode 里选自己的 iPhone，Signing & Capabilities 选自己的 Apple ID（免费个人账号可装，7 天有效，到期重装）。
4. 运行 → 首次填电脑地址（例 `192.168.16.100:8443`）→ 连接电脑。
   iPhone 和电脑要连同一个 Wi‑Fi；首次会弹麦克风/相机权限 → 允许。

### 方式 B：没 Mac → GitHub Actions 出未签名 IPA + 自签工具安装
1. GitHub 仓库 → Actions → build-apps → Run workflow。
2. 跑完下载 Artifact `Malink-iOS-unsigned` → `Malink-iOS-2.3.0-unsigned.ipa`。
3. 用 **Sideloadly**（Windows 版即可）或爱思助手，登录自己的 Apple ID 自签安装到 iPhone。
4. 自签应用 7 天到期需重签。

> 说明：iOS 工程**未在 Xcode 中编译验证**；若 CI 报编译错，把日志发我，按错改到过。
> 苹果规定：要"扫码下载长期使用"必须上 App Store 或 TestFlight（需 $99/年 Apple Developer 账号），
> 自签只能自己设备用。

## 三、iOS/Android 为什么做成 WebView 壳
手机端的说话、降噪、Opus、切换电脑等全部逻辑在电脑端下发的手机页面里（`index.html`），
所以 APP 只负责：记住电脑地址、放行自签证书、授予麦克风/相机权限、全屏承载页面。
好处：电脑端升级页面后，手机 APP 不用重装就同步升级。