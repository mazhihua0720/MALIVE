# MALIVE 架构说明

> 面向使用者、二次开发者和协作者。本文只描述当前仓库中已经存在的代码结构、已经验证过的主链路，以及仍处于雏形或需要继续实测的部分；不把规划中的能力写成已经正式发布。

更新时间：2026-12-26

---

## 1. MALIVE 是什么

MALIVE（开发期源码名 MicLink / Malink）是一套“手机采集音频 → 网络传输 → Windows 电脑接收 → 写入虚拟麦克风 → 第三方软件使用”的音频路由系统。

它主要解决：

- 电脑没有合适麦克风，用手机替代。
- 在豆包、千问、WorkBuddy、会议、直播、录音和听写软件之间共用同一个虚拟麦克风。
- 手机和电脑在同一局域网，或通过异地组网、中继服务器连接。
- 多台手机、多台电脑之间进行设备绑定、命名和目标切换。
- 在 Windows 上通过可选的本地语音调度器，说唤醒词后唤起或切换 AI 应用，并尝试触发语音输入。

MALIVE **不是**豆包、千问、WorkBuddy 等第三方应用的官方插件，也不承诺所有客户端版本、所有操作系统和所有网络环境都能开箱即用。

---

## 2. 当前能力状态

| 模块 | 当前状态 | 说明 |
|---|---|---|
| 手机浏览器录音页面 | 基础可用 | 支持 HTTPS 页面、麦克风授权、按住说话/持续收音等交互；受手机浏览器后台和锁屏策略限制。 |
| Windows 接收服务 | 基础可用 | `server.py` 提供 HTTPS、WebSocket、二维码、设备管理和音频接收。 |
| VB-Cable 输出 | 已验证主链路 | 音频写入 `CABLE Input`，第三方软件从 `CABLE Output` 采集。 |
| 音频处理管道 | 已实现 | 包含 Opus/Ogg 解封装、抖动缓冲、解码、RNNoise 降噪、高通、AGC/限幅等处理。 |
| 扫码/IP 添加电脑 | 已实现基础版 | 支持二维码、设备命名、手动 IP/端口等入口。 |
| 多电脑切换与转发 | 代码已包含 | 包含目标选择、节点连接、中继路径、热备接管等逻辑；复杂网络需按实际环境压测。 |
| 局域网发现 | 代码已包含 | 包含 UDP 广播/探测相关逻辑，不同网卡、防火墙和虚拟网卡可能影响发现结果。 |
| 中央服务 | 雏形/可自托管 | `central/central.py` 提供节点注册、信令转发、版本清单、更新包下载和兜底中继；管理后台仍属于基础版本。 |
| 自动更新 | 雏形 | 包含版本检查、清单、更新脚本、备份/回滚相关设计；正式分发前需要代码签名、稳定版本通道和更多机器验证。 |
| Windows 语音调度器 | 实验性 | `voice_router.py` 可监听本地虚拟麦克风并尝试唤起应用、点击语音按钮或发送 `Win+H`；真实落字需逐应用、逐版本验收。 |
| macOS/iOS/Android 打包 | 工程雏形 | `packaging/` 下有构建脚本或原生工程，但不等于已经完成应用商店审核、签名、公证和全机型测试。 |

---

## 3. 总体架构图

```mermaid
flowchart LR
    subgraph Phone["手机端"]
        UI["index.html<br/>录音/连接/扫码/设备切换"]
        MIC["手机麦克风"]
        ENC["浏览器音频采集与编码<br/>Opus/Ogg 等"]
        MIC --> UI --> ENC
    end

    subgraph Network["网络层"]
        LAN["同一局域网 / Wi-Fi"]
        VPN["异地组网<br/>如蒲公英等虚拟局域网"]
        RELAY["节点中继 / 中央兜底中继"]
        ENC --> LAN
        ENC --> VPN
        ENC --> RELAY
    end

    subgraph PC["Windows 电脑端"]
        HTTP["HTTPS 静态页面与二维码<br/>server.py"]
        WS["WebSocket 会话<br/>手机连接 /relay / 节点转发"]
        PIPE["micpipe.py<br/>解封装、抖动缓冲、解码、降噪、AGC"]
        OUT["sounddevice 播放流"]
        CABLE_IN["CABLE Input<br/>虚拟扬声器/录音写入端"]
        CABLE_OUT["CABLE Output<br/>虚拟麦克风采集端"]

        HTTP --> UI
        WS --> PIPE --> OUT --> CABLE_IN
        CABLE_IN -. VB-Cable 内部路由 .-> CABLE_OUT
    end

    subgraph Apps["第三方应用"]
        DOUBAO["豆包"]
        QWEN["千问"]
        WB["WorkBuddy"]
        MEETING["会议/直播/录音"]
        CLI["Codex/Claude/终端/编辑器"]
        DICT["Windows 听写"]
    end

    CABLE_OUT --> DOUBAO
    CABLE_OUT --> QWEN
    CABLE_OUT --> WB
    CABLE_OUT --> MEETING
    CABLE_OUT --> CLI
    CABLE_OUT --> DICT

    VR["voice_router.py<br/>可选本地唤醒与窗口自动化"] -. 聚焦/点击/Win+H .-> DOUBAO
    VR -. 聚焦/点击/Win+H .-> QWEN
    VR -. 聚焦/点击/Win+H .-> WB
    VR -. Win+H 听写 .-> CLI
```

默认情况下，声音只进入虚拟录音通道，不会从电脑扬声器外放。这样可以避免扬声器声音再次被麦克风采集而产生回音或啸叫。

---

## 4. 核心进程和文件

```text
MALIVE/
├─ README.md
├─ requirements.txt
├─ setup_new_pc.ps1
├─ drivers/
│  └─ VB-CABLE 驱动包
├─ docs/
│  ├─ ARCHITECTURE.md
│  └─ VOICE_ROUTER.md
└─ mic-link/
   ├─ server.py              # HTTPS/HTTP、WebSocket、设备、二维码、中继、更新与中央连接
   ├─ index.html             # 手机端单页界面和录音逻辑
   ├─ micpipe.py             # 音频解封装、抖动缓冲、解码、降噪和音量处理
   ├─ malink_tray.py         # Windows 托盘入口
   ├─ set_volume.py          # 音频设备/音量辅助
   ├─ voice_router.py        # 可选：本地唤醒词、应用发现、窗口切换和听写动作
   ├─ voice_keywords.txt     # 唤醒词 token 与识别标签
   ├─ voice_apps.example.json# 语音应用配置模板；真实 voice_apps.json 不提交
   ├─ requirements-voice.txt  # 语音调度器可选依赖
   ├─ test_chain.py          # 音频链路测试脚本
   ├─ test_opus.py           # Opus 链路测试脚本
   ├─ record_live.py         # 录音/抓流诊断脚本
   ├─ monitor.py             # 运行状态监控辅助
   ├─ wincompat.py           # Windows 兼容性辅助
   ├─ update_apply.ps1       # 更新应用脚本
   ├─ install_client.ps1     # Windows 客户端安装辅助
   ├─ central/
   │  ├─ central.py          # 中央信令、版本接口、更新包和兜底中继
   │  ├─ admin.py            # 管理/授权相关基础逻辑
   │  ├─ admin_store.json    # 本机管理状态，不应公开真实敏感数据
   │  ├─ manifest.json       # 版本清单示例/当前清单
   │  └─ pkg/                # 更新包目录
   └─ packaging/
      ├─ windows/            # Windows 打包脚本和说明
      ├─ android/            # Android WebView 工程与构建脚本
      ├─ ios/                # iOS 原生/WebView 工程
      ├─ macos/              # macOS 构建脚本和依赖
      └─ ci/                 # CI 示例
```

---

## 5. 一条音频是怎么到 AI 软件的

### 5.1 建立连接

1. Windows 启动 `server.py`。
2. 服务在本机生成或使用已有 HTTPS 证书，并输出局域网访问地址。
3. 电脑端二维码页面把地址、设备标识等信息编码成二维码。
4. 手机扫码后打开 `https://<电脑地址>:<端口>/`。
5. 手机用户允许浏览器使用麦克风，并完成设备命名或绑定。
6. 手机与电脑建立 WebSocket 连接，后续控制消息和音频二进制帧复用该通道。

### 5.2 音频处理

当前音频主链路可以概括为：

```text
手机麦克风 PCM
  → 浏览器编码/封装
  → WebSocket 二进制帧
  → server.py 接收并交给音频管道
  → micpipe.py 解封装、排序、抖动缓冲、丢包隐藏
  → ffmpeg/RNNoise/滤波/AGC/限幅
  → 重采样与 PCM 播放回调
  → CABLE Input
  → VB-Cable 内部路由
  → CABLE Output
  → 第三方应用
```

设计上的关键点：

- **20ms 级音频帧**：平衡延迟和传输效率。
- **序号与抖动缓冲**：网络轻微乱序、抖动时先缓存少量帧。
- **丢包处理**：等待超时后跳过缺帧，并依赖解码器的丢包隐藏能力。
- **降噪与音量链**：降低环境噪声、低频轰鸣和音量突变；降噪强度过高也可能损伤人声，需要按真实设备试听调整。
- **麦克风生命周期**：手机停止说话、断开或通话占用时，应释放采集和播放管道，避免长期占用虚拟音频通道。

### 5.3 为什么 AI 软件里要选 CABLE Output

VB-Cable 会创建一对虚拟设备：

- `CABLE Input`：给程序写入声音，相当于虚拟扬声器。
- `CABLE Output`：给其他程序录音，相当于虚拟麦克风。

MALIVE 把处理后的音频播放到 `CABLE Input`，豆包、千问、WorkBuddy、会议软件等从 `CABLE Output` 录音。这和真实麦克风进入应用的方式一致。

如果在 Windows 声音设置里开启 `CABLE Output` 的“侦听此设备”，声音会从物理扬声器播放。该功能只建议临时排查使用，长期开启容易形成回声和啸叫。

---

## 6. 多电脑、中继和中央服务

### 6.1 当前连接路径

代码中的节点连接不是单一固定地址，而是按目标生成候选路由：

```mermaid
flowchart TD
    A["手机或入口电脑"] --> B{"选择目标电脑"}
    B --> C["局域网/虚拟局域网直连<br/>wss://目标IP:端口/relay"]
    B --> D["邻近 PC 节点中继<br/>按 RTT/可用性排序"]
    B --> E["中央服务器兜底<br/>节点反向常连 + /relay?to=ID"]
    C --> F["目标电脑音频管道"]
    D --> F
    E --> F
```

涉及的主要实现位置：

- `build_routes()`：生成直连、节点中继和中央兜底候选路径。
- `rank_relays()`：根据节点状态、延迟等信息排序中继候选。
- `relay_loop()`、`_link_connect()`、`_link_reader()`：建立和维护节点间链路。
- `relay_hop()`：把一个节点的消息流转发到另一个目标节点。
- `central_task()`：PC 节点连接中央服务并同步节点名单。
- `central_agent_task()`：通过中央反向通道接收兜底消息。
- `central/central.py`：维护节点注册、信令转发和 `/relay` 兜底中继。

### 6.2 不要误解为完整商业级 P2P 网络

当前代码包含直连、中继、节点发现和中央兜底，但**不等同于已经完成完整 STUN/TURN、NAT 穿透、全球调度、计费和高并发音频中继集群**。

跨公网使用时，更稳妥的现实方案是：

1. 手机和电脑加入同一可信虚拟局域网，例如蒲公英等组网工具。
2. 或使用可访问的云服务器运行中央/中继服务，并自行完成带宽、证书、防火墙、鉴权和运维。
3. 正式对外提供服务前，补充账号体系、设备归属校验、限流、日志审计、中继容量规划和端到端加密评估。

---

## 7. 设备、配置和本地状态

仓库中可能出现的本地文件包括：

| 文件/目录 | 用途 | 提交建议 |
|---|---|---|
| `pcs.json` | 本地电脑/节点列表或连接状态 | 可能含 IP、设备 ID，不建议提交真实个人数据。 |
| `name.txt` | 本机设备名称 | 可按需要忽略。 |
| `voice_apps.json` | 语音调度器本机校准坐标、应用匹配配置 | 已在同步规则中排除；只提交 `voice_apps.example.json`。 |
| `voice_router.log`、`*.log` | 运行日志 | 不提交。 |
| `cert.pem`、`key.pem` | HTTPS 证书和私钥 | 严禁提交。 |
| `geo.json`、`apply.json` | 地理位置或更新申请等运行数据 | 不提交。 |
| `*.wav` | 测试录音或用户语音 | 不提交。 |
| `__pycache__/`、`updates/` | 缓存和更新临时目录 | 不提交。 |
| `central/admin_store.json` | 中央管理状态 | 公开仓库中只应保留脱敏示例，不能包含真实密码、令牌或客户信息。 |

---

## 8. 语音调度器在整体架构中的位置

`voice_router.py` 是一个**可选的本机自动化模块**，不属于音频传输主链路。

它自己监听 `CABLE Output`，使用本地关键词识别模型判断唤醒词，然后执行：

```text
唤醒词
  → 找到或启动目标窗口
  → 置前窗口
  → GUI 应用：UIA 查找按钮 / 比例坐标点击
  → CLI、终端、编辑器：发送 Win+H 系统听写
```

详细配置、唤醒词 token、校准、排障和二次开发方法见：

- [Windows 语音路由说明书](./VOICE_ROUTER.md)

需要特别注意：语音调度器听到唤醒词，不代表目标应用一定完成了语音转文字。最后一步取决于目标窗口焦点、按钮状态、系统听写语言、麦克风权限、管理员权限隔离和客户端版本。

---

## 9. 更新、打包和分发

### 9.1 源码运行

```powershell
python -m pip install -r requirements.txt
cd mic-link
python server.py
```

新 Windows 机器也可以先检查：

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_new_pc.ps1
```

### 9.2 打包工程

- Windows：`mic-link/packaging/windows/build_win.ps1`
- Android：`mic-link/packaging/android/build_android.ps1`
- iOS：`mic-link/packaging/ios/project.yml` 和原生工程
- macOS：`mic-link/packaging/macos/build_mac.sh`
- CI 示例：`mic-link/packaging/ci/build-apps.yml`

这些工程可以作为自动化基础，但正式分发前还需要：

- Windows 代码签名和安装包测试。
- Android keystore、权限、目标 SDK 和商店资料。
- iOS/macOS 开发者证书、描述文件、公证和沙盒权限。
- 版本号、更新清单、灰度、回滚和崩溃收集。

---

## 10. 推荐的二次开发入口

| 需求 | 优先阅读文件 |
|---|---|
| 修改手机页面、按钮、双语、扫码交互 | `mic-link/index.html` |
| 修改 WebSocket 消息、设备绑定、连接切换 | `mic-link/server.py` |
| 修改音频解码、降噪、缓冲和音量 | `mic-link/micpipe.py` |
| 修改托盘、开机启动和桌面入口 | `mic-link/malink_tray.py`、`install_client.ps1` |
| 增加唤醒词或适配桌面 AI 应用 | `mic-link/voice_router.py`、`voice_keywords.txt`、`voice_apps.example.json` |
| 修改中央信令、版本接口、兜底中继 | `mic-link/central/central.py` |
| 修改管理后台和授权逻辑 | `mic-link/central/admin.py`、`central/admin_store.json` |
| 修改安装包 | `mic-link/packaging/` |

建议每次改动至少完成以下验证：

1. Python 语法编译：`python -m py_compile <改动文件>.py`。
2. 不触发真实点击的只读检查：`python voice_router.py --doctor`。
3. 音频链路测试：按 `test_chain.py`、`test_opus.py` 的实际参数执行。
4. 真机验证：手机扫码、说话、目标应用选择 `CABLE Output`、文字或录音结果落框。
5. 检查 Git 暂存区，确认没有证书、私钥、日志、录音、IP 状态和个人配置。

---

## 11. 已知架构限制

1. **浏览器后台限制**：手机锁屏、切后台或系统回收浏览器后，WebSocket 和麦克风可能暂停。
2. **网络路径不确定**：运营商 NAT、防火墙、虚拟网卡和 Wi-Fi 隔离会影响直连与局域网发现。
3. **虚拟声卡依赖**：Windows 主链路依赖 VB-Cable；macOS 需要另一套虚拟音频方案和权限配置。
4. **桌面自动化脆弱性**：窗口标题、进程名、控件树、DPI、窗口尺寸和客户端改版都会影响定位。
5. **管理员权限隔离**：普通权限进程可能无法向管理员窗口注入键鼠事件。
6. **CLI 没有统一麦克风按钮**：Codex、Claude Code、终端等场景依赖系统听写、终端焦点和光标位置。
7. **中央服务不是现成商用后端**：账号、计费、多租户、审计、弹性中继和安全防护仍需补齐。
8. **隐私风险**：音频、日志、截图、设备 ID、IP、二维码和管理后台数据都可能包含个人信息，公开 Issue 前必须脱敏。

---

## 12. 后续建议优先级

如果目标是让更多普通用户安装使用，建议按以下顺序推进：

1. **稳定 Windows 单机主链路**：安装驱动、启动服务、扫码、发声、AI 软件收声。
2. **建立语音适配验收表**：每个应用记录版本、窗口比例、UIA 控件、听写结果和失败截图。
3. **完善一键安装和卸载**：虚拟声卡、防火墙、开机启动、默认麦克风和版本更新可回滚。
4. **补强设备账号体系**：设备归属、配对确认、远程解绑、访问令牌和操作审计。
5. **再做公网中继和 macOS**：先明确服务器带宽、隐私政策和虚拟声卡方案。
6. **最后推进应用商店封装**：在核心链路和安装升级稳定后再处理签名、公证和商店审核。
