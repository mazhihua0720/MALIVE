# MALIVE · 把手机变成电脑的无线麦克风

> 不用买麦克风，不用来回拔插设备。打开手机网页，电脑上的豆包、千问、WorkBuddy、会议、直播和听写软件，就能直接听到你说话。

MALIVE（开发期源码名：MicLink / Malink）是一套面向个人创作者、客服、AI 重度用户和二次开发者的**手机无线麦克风 + 多设备音频路由方案**。手机负责采集和传输，Windows 电脑负责接收，并把声音写入虚拟声卡，让普通应用把它当成一个真实麦克风。

## 下载安装

- 下载中心：<https://mazhihua0720.github.io/MALIVE/>
- GitHub Release：<https://github.com/mazhihua0720/MALIVE/releases/tag/v2.4.1>
- Windows 10/11 x64 测试包与 Android 7.0+ APK 见 Release 资产。
- VB-CABLE 为 VB-Audio 捐赠软件，请从官网下载：<https://vb-audio.com/Cable/>。

## 它能解决什么问题

- **电脑没有合适麦克风**：手机就是现成的高质量输入设备。
- **多个 AI 软件来回切换**：豆包、千问、WorkBuddy、会议、录音和听写工具统一选择 `CABLE Output`，不用反复插拔。
- **手机和电脑不在同一位置**：局域网可直接使用；配合蒲公英等异地组网，也能在外网把声音送回家里或办公室电脑。
- **按住说话 / 常开收音两种习惯**：支持 PTT 按住发送，也支持持续收音模式。
- **弱网和通话占用**：Opus 编码、抖动缓冲、丢包补偿、降噪和麦克风生命周期释放，减少卡顿、回音和占用冲突。
- **多台电脑、多台手机**：支持扫码绑定、设备命名、电脑切换和局域网转发，后续可扩展统一信令与中继服务器。

## 当前可用能力

- Windows 电脑端接收服务与托盘入口。
- 手机浏览器页面，无需先安装应用即可完成主要流程。
- 音频写入 VB-Cable 虚拟声卡，供 AI 客户端、会议、录音和听写软件使用。
- 扫码添加电脑、IP/端口添加、设备命名与切换。
- Opus 音频传输、自适应码率、抖动缓冲、PLC、RNNoise 降噪等音频链路。
- 中英双语界面。
- 节点更新、版本清单、校验、备份、回滚和中央管理后台雏形。
- 可选实验模块 `voice_router.py`：在本机监听唤醒词并尝试切换/唤起对应 AI 客户端。该模块依赖额外语音模型和桌面控件适配，属于进阶实验功能，不代表所有客户端版本都已稳定兼容。

> 说明：当前主验证环境是 **Windows 10/11 + Android/iOS 手机浏览器**。macOS 原生端、应用商店安装包和部分系统版本适配仍需按 `mic-link/README.md` 的状态逐项实测，不应视为已经正式发布。

## 文档导航

- [整体架构说明](docs/ARCHITECTURE.md)：手机采集、音频管道、VB-Cable、多电脑中继、中央服务、模块职责和二次开发入口。
- [Windows 语音路由说明书](docs/VOICE_ROUTER.md)：唤醒词、应用发现、UIA/坐标点击、`Win+H` 听写、配置字段、校准、排障和新应用适配模板。

## 快速开始

### 1. 安装虚拟声卡

从 [VB-Audio 官网](https://vb-audio.com/Cable/)下载并以管理员身份安装 VB-CABLE：

- 安装后建议重启电脑。
- 在 Windows 声音设置里能看到 `CABLE Input` 和 `CABLE Output`。
- 驱动授权、批量部署和分发条款以 VB-Audio 官方说明为准。

### 2. 安装 Python 依赖

建议使用 Python 3.11–3.13，在仓库根目录执行：

```powershell
python -m pip install -r requirements.txt
```

也可以使用一键部署脚本：

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_new_pc.ps1
```

### 3. 启动电脑端服务

```powershell
cd mic-link
python server.py
```

启动后终端会显示类似地址：

```text
https://192.168.x.x:8443
```

电脑浏览器也可以打开：

```text
https://127.0.0.1:8443/qr
```

### 4. 手机连接

1. 手机和电脑处于同一局域网，或已经加入同一异地组网。
2. 用手机扫描电脑上的二维码。
3. 输入设备名称并允许浏览器使用麦克风。
4. 按住页面按钮说话，或切换到常开模式。

### 5. 给 AI 软件选择麦克风

在豆包、千问、WorkBuddy、会议或录音软件的麦克风设置中选择：

```text
CABLE Output (VB-Audio Virtual Cable)
```

如果希望电脑音箱也回放手机声音，请谨慎开启 Windows 的“侦听此设备”；开启后可能产生回音或啸叫，不建议长期打开。

## 工作原理

```text
手机麦克风
   ↓ 浏览器采集 / Opus 编码
HTTPS / WebSocket / 局域网或异地组网
   ↓
Windows 接收服务 server.py
   ↓ 解码、抖动缓冲、降噪、AGC、限幅
CABLE Input
   ↓ VB-Cable 内部路由
CABLE Output
   ↓
豆包 / 千问 / WorkBuddy / 会议 / 直播 / 听写软件
```

默认情况下，声音进入的是**录音通道**，不会自动从电脑扬声器播放。这和真实麦克风不会默认外放是同一个设计，目的是避免啸叫和回音。

## 面向二次开发者

仓库主要目录：

```text
MALIVE/
├─ mic-link/             # 核心源码、手机页面、服务端、更新与部署脚本
│  ├─ server.py          # HTTPS/WebSocket 服务、设备管理、音频接收与路由
│  ├─ index.html         # 手机端录音、连接状态、扫码绑定和双语 UI
│  ├─ micpipe.py         # 解码、抖动缓冲、降噪和音频处理管道
│  ├─ voice_router.py    # 可选：本地唤醒词与桌面应用切换实验模块
│  ├─ central/           # 中央信令、更新清单和管理后台雏形
│  └─ packaging/         # Windows/Android/iOS/macOS 打包工程与说明
├─ drivers/              # VB-CABLE 驱动包
├─ requirements.txt      # 核心 Python 依赖
├─ setup_new_pc.ps1      # 新 Windows 电脑部署脚本
└─ README.md
```

常见二次开发入口：

- **改手机界面**：`mic-link/index.html`。
- **改音频处理**：`mic-link/micpipe.py`。
- **改设备注册、WebSocket 或更新接口**：`mic-link/server.py`。
- **接入自己的中继/账号系统**：参考 `mic-link/central/` 的信令与节点管理结构。
- **增加唤醒词或适配新的 AI 客户端**：参考 `mic-link/voice_router.py` 和 `voice_keywords.txt`。

如果要启用实验性语音调度器，还需要额外安装桌面自动化和本地语音识别依赖，并自行下载对应 KWS 模型：

```powershell
python -m pip install -r mic-link/requirements-voice.txt
```

Windows 语音调度器常用命令：

```powershell
cd mic-link

# 只读自检：模型、CABLE Output、开始菜单缓存、当前窗口匹配
python voice_router.py --doctor

# 查看已配置应用、窗口状态和启动入口
python voice_router.py --list --discover

# 立即测试某个动作，例如聚焦终端并发送 Win+H 听写
python voice_router.py --test terminal

# 校准图形界面应用的麦克风按钮：倒计时内把鼠标移到按钮上，不要点击
python voice_router.py --calibrate doubao --seconds 8

# 正式常驻监听
pythonw voice_router.py
```

当前适配思路分为两类：

- **图形客户端**（豆包、千问、WorkBuddy 等）：启动/置前窗口后，先尝试通过 UI 控件名和 `AutomationId` 查找“语音/麦克风/听写”按钮；找不到时再使用内置比例或 `--calibrate` 校准坐标。
- **终端和输入框类工具**（Codex、Claude Code、PowerShell、VS Code、Cursor 等）：这类界面通常没有统一麦克风按钮，因此聚焦后发送 Windows `Win+H` 系统听写，把语音转成文字输入当前光标位置。Codex/Claude Code 会结合窗口标题、进程命令行和子进程区分目标，避免把普通 PowerShell 窗口误判成 CLI 会话；未运行时可按 `launch_args` 直接执行 `codex` 或 `claude`。

唤醒词在 `voice_keywords.txt` 中维护，应用映射、命令行匹配、启动参数和校准坐标在 `voice_apps.json` 中覆盖；可复制 `voice_apps.example.json` 后修改。桌面客户端改版、管理员权限窗口、多终端会话、系统听写语言和麦克风隐私设置都可能影响自动化结果；它是辅助功能，不承诺所有第三方版本永久兼容，真实点击和听写落字仍需在本机用真人语音验收。

## 网络与部署建议

- 同一 Wi-Fi/局域网下延迟最低。
- 外网使用时可采用蒲公英、Tailscale 等组网方案；本项目不强制绑定某一家组网服务商。
- 公网部署建议放在反向代理、防火墙和域名证书之后，不要把自签证书私钥提交到仓库。
- 中央服务器当前更适合承担信令、版本清单和更新下发；高并发音频中继仍需结合实际服务器带宽继续压测。

## 隐私与安全

- 仓库不提交 `cert.pem`、`key.pem`、日志、录音文件、`geo.json`、`apply.json`、缓存和更新目录。
- 局域网自签证书应在本机生成，私钥不要公开。
- 音频默认在你的设备和电脑之间传输；是否经过中继取决于你的网络与部署配置。
- 公开 Issue、日志或截图前，请再次检查 IP、账号、设备 ID、二维码和服务器地址。

## 已知限制

- 手机浏览器切后台、锁屏或被系统回收后可能断流，页面会尝试自动重连。
- 不同 Android/iOS 浏览器对后台麦克风、WebRTC 和自动播放策略存在系统限制。
- 异地组网的延迟和稳定性取决于运营商、组网节点和上行带宽。
- 桌面客户端的按钮位置会随版本变化，自动点击/唤醒功能需要按具体版本维护控件定位。
- 本项目不提供绕过平台规则、破解付费能力或保证第三方客户端兼容的能力。

## 协议与授权

当前仓库仅开放代码浏览、学习和 Issue 交流。未经作者书面授权，不建议将本项目或衍生版本用于商业售卖、闭源封装或对外提供付费服务。

---

如果这个项目对你有用，欢迎提交 Issue、使用反馈或适配记录。你最需要先验证的是：**手机能打开页面、电脑能收到音频、目标 AI 软件的麦克风选择正确**。这三步通过后，再继续折腾自动切换、外网中继和安装包。
