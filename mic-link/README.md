# Malink 第一版使用说明

手机当电脑无线麦克风：按住说话 / 常开收音，声音直接进电脑虚拟声卡，AI 软件当麦克风用。

## 一、电脑端准备（一次性）

1. 安装 Python 依赖（已装可跳过）：
   ```
   python -m pip install websockets sounddevice numpy cryptography
   ```
2. 安装 VB-Cable 虚拟声卡（已装可跳过）：
   - 官方下载：https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip
   - 解压后右键“以管理员身份运行” VBCABLE_Setup_x64.exe → Install Driver
   - 静默安装（管理员 PowerShell）：`.\VBCABLE_Setup_x64.exe -i -h`
3. 防火墙放行端口（管理员 PowerShell，一次性）：
   ```
   netsh advfirewall firewall add rule name="Malink" dir=in action=allow protocol=TCP localport=8443
   ```

## 二、启动

```
python server.py
```

- 程序会自动生成自签名证书、自动找 CABLE Input。
- 没装 VB-Cable 时会临时走默认扬声器（能听到手机声音就说明链路通了）。
- 窗口会显示手机访问地址，例如 `https://192.168.16.164:8443`。

## 三、手机端

1. 手机连**和电脑同一个 Wi-Fi**。
2. 浏览器打开上面的地址。
3. 证书警告：点“高级 → 继续访问”（自签名证书，局域网内安全）。
4. 点大按钮 → 允许麦克风权限。
5. **按住说话，松开即停**；或打开“常开模式”持续收音。

## 四、AI 软件设置

在豆包 / 会议 / 直播等软件的麦克风设置里选择：**CABLE Output (VB-Audio Virtual Cable)**。

## 五、常见问题

- 手机打不开页面：检查是否同一 Wi-Fi、防火墙是否放行 8443、电脑 IP 是否变化。
- 没声音：看电脑端窗口有没有 `[PTT] 按下` 日志；确认 AI 软件选的是 CABLE Output。
- 延迟大：离路由器近一点；本版本缓冲已压到约 0.1~0.3 秒（局域网）。
- 苹果手机锁屏会停：保持屏幕常亮（页面已尽量申请屏幕常亮）。

## 六、文件说明

- `server.py`：电脑端接收程序（HTTPS + WebSocket + 虚拟声卡写入）
- `index.html`：手机端页面（由 server.py 直接托管，无需单独部署）
- `cert.pem / key.pem`：首次运行自动生成

## 七、音频与传输架构（v2 弱网高保真版）

### 1. 采集与编码（手机端）
- 48kHz 单声道采集，WebRTC 三件套全开：回声消除 / 噪声抑制 / 自动增益（手机侧第一道降噪）。
- 支持 WebCodecs 的浏览器走 **Opus**：20ms 帧、voip 模式、complexity 10、inbandFEC。
  码率阶梯 64/48/32/24/16 kbps，每 2 秒按 RTT 与发送积压自适应升降——
  网络差自动降码率保连贯，网络好自动升码率保音质。
- 不支持 WebCodecs 的老浏览器自动回退 PCM16 16k 通道（hello 协商，服务端双通道兼容）。
- 发送积压超阈值时丢最旧帧保实时：帧序号留下缺口，由服务端丢包隐藏补齐，不卡顿不积压。

### 2. 传输与抗弱网（服务端）
- 每帧 4 字节序号 + Opus 负载；服务端 60ms 抖动缓冲重排/等包，迟到帧丢弃、缺帧超时跳过
  （Ogg granule 缺口触发 libopus 丢包隐藏 PLC）。
- 管道**连接即热备**：手机一连上就启动解码管道，按压无需冷启动；松开只静音不杀管道。
- 声卡侧 120 块队列 + 100ms priming，吸收网络抖动；队列满丢最旧保实时。
- 实测（本机全链路）：Opus 通道相关性 0.87~0.90、PCM 回退 0.956；欠载 0、丢帧 0；
  按下到首 PCM 约 0.23s（含测试注入偏移），局域网 RTT 1~2ms。

### 3. AI 清晰化链路（服务端 micpipe.py）
- Opus 解码（ffmpeg libopus）→ **RNNoise 神经网络降噪（arnndn + rnnoise.rnnn 模型）**
  → 80Hz 高通去 rumble → 压缩器 AGC（-20dB/3:1 +8dB makeup）→ 限幅 0.95 防破音
  → 48k PCM 写入 CABLE Input。低码率弱网下语音仍干净响亮。
- 模型文件 `rnnoise.rnnn`（GregorR/rnnoise-models，beguiling-drafter）。

### 4. 麦克风占用生命周期（不抢麦）
- 按下 / 开常开才 getUserMedia；**松手 / 关常开 / 切后台立即 stop tracks + close AudioContext
  + 清缓冲 + 释放屏幕常亮锁**——来电、微信电话随时可以拿走麦克风。
- 系统抢麦（track.onended）：立即让出并提示"麦克风被系统占用"；常开模式下每 2 秒自动重试拿回。
- 回到前台：常开模式自动恢复收音。

### 5. 网络边界与下一步（2G/3G/4G/5G 场景）
- 当前为**局域网架构**：手机与电脑同 Wi-Fi 时上述全部生效；Wi-Fi 信号差即"弱网"，
  自适应码率 + 抖动缓冲 + PLC 负责兜底。
- 手机走蜂窝网络（2G~5G）时无法直连局域网 IP——需要一台有公网 IP 的中继服务器
  （或 frp/内网穿透）：手机 → 公网中继 → 电脑出站连接中继。协议已按中继友好设计
  （二进制帧 + 序号 + 控制帧分离，现有 /relay 转发通道可复用）。
  需要时下一步即可加"公网中继模式"，本页无需改动。
## 八、中英双语（v2.1 已实现）

- 页面全部文案（徽章/状态行/常开卡片/切换条/帮助/扫码与添加弹窗/标题）走中英字典 `I18N`。
- **自动识别**：页面连上后发 `{type:"geo"}`，服务端按客户端**物理 IP** 查归属国家
  （ip-api.com 主源 + ipwho.is 备源，结果缓存 geo.json）：CN→中文，其他国家→英文；
  私网 IP 或查询失败→回退浏览器语言（navigator.language）。
- **手动切换**：使用帮助下方按钮（中文态显示 English / 英文态显示 中文），
  选择写入 localStorage(`malink_lang`)，**手动优先于自动**，刷新/重开保持。
- 电脑端 /qr 二维码页中英双行提示。电脑名称为用户自起名，不翻译。

## 九、演进设计：P2P 网状中继 + 总服务器只管更新（待公网机器后实施）

目标（用户诉求）：没有单一中间服务器扛流量；所有电脑/手机节点互为中继；
通信就近匹配省流量省算力；只保留一台总服务器负责"一更新、全部自动更新"。

### 1. 节点角色
| 角色 | 职责 | 流量占比 |
|---|---|---|
| 总服务器（公网） | 信令/节点登记册、版本清单与安装包下发、TURN 兜底中继 | 极小（KB 级信令+更新包） |
| 电脑节点 | 收麦 endpoint + **中继转发**（现有 /relay 扩展为多跳） | 承担媒体 |
| 手机节点 | 浏览器 WebRTC DataChannel / WSS 客户端 | 媒体源 |

### 2. 媒体路径优先级（就近匹配）
1. **直连**：同局域网 WSS（现状）；跨网时 WebRTC ICE 打洞直连。
2. **最近中继节点**：候选节点 RTT 探测排序，选最低者转发（网状，任一在线节点可中继）。
3. **总服务器 TURN 兜底**：仅当 1、2 全不可达（如双方都在对称 NAT 后）。

### 3. 物理约束（通讯专家口径，不夸大）
- 浏览器只能走 WebRTC 做 P2P 打洞（STUN 协助）；**4G/5G 普遍是运营商级对称 NAT（CGNAT）**，
  打洞成功率低——纯 P2P"零服务器"在蜂窝网下不成立，中继不可省。
- 但中继可以**分布到所有在线节点**（就近），总服务器只跑信令与更新，
  带宽/算力成本≈0，达成"没有中间服务器扛流量"的实际效果。
- 节点发现：局域网沿用 UDP beacon；跨网由总服务器登记册下发候选 + RTT 实测排序。

### 4. 总服务器更新通道（一更新全部自动更新）
- 清单 `manifest.json`：{version, channel(stable/beta), url, sha256, min_version}。
- 电脑节点：启动时 + 每小时拉清单；下载→sha256 校验→备份旧目录→替换→重启计划任务；
  失败自动回滚备份。beta 通道先灰度一台再全量。
- 手机页面：/api/version 对比页面构建号，有新版显示"发现新版本·点按刷新"横幅。

### 5. 实施分期
- P1 双语 + IP 自动识别：**已完成（本节八）**。
- P2 公网信令 + 更新服务器：需要一台公网 IP 机器（最便宜轻量云即可，媒体不过它）。
- P3 WebRTC P2P + 网状中继就近路由。
- P4 TURN 兜底 + 灰度更新全量铺开。

## 十、自动更新通道（v2.2 已实现并本地模拟实测）

### 组件
- `central/central.py`：总服务器。WSS 信令登记册（register/ping/candidates/nodes 广播、60s 离线剔除）
  + `/manifest.json` + `/api/version` + `/pkg/<name>` 安装包下发。**媒体音频不经过它**。
- `central/deploy_central.sh`：公网机一键部署（Ubuntu/Debian，root）：
  `bash deploy_central.sh <公网IP> [443]` → 装依赖、生成自签证书(SAN=IP)、ufw 放行、systemd 常驻自启。
- `make_pkg.py`：发布打包。`python make_pkg.py <版本> <页面构建号>` → central/pkg/zip + manifest(sha256)。
  包内写入 VERSION；**节点私有文件不入包**（central.txt/autoupdate.on/name.txt/pcs.json/geo.json/cert/key），
  由执行器原地保留。
- `update_apply.ps1`：更新执行器。停服务→全量备份→**原地覆盖**（不重命名运行目录，避 Windows 工作目录锁）
  →启动→curl.exe -k 健康检查 45s（10s/25s 重试启动）→失败自动回滚并写 update_failed.json 防同版本死循环。
- `server.py`：update_task（启动+6s 与每小时拉清单、下载、sha256 校验、暂存、交执行器）；
  central_task（向总服务器信令登记）；`/api/version`（供手机横幅）。
- `index.html`：PAGE_BUILD 常量 + 30s 轮询 /api/version，发现更新出中英横幅"发现新版本·点按刷新"。

### 发布与接入流程
1. 开发机：`python make_pkg.py 2.1.2 20261224`；
2. 把 `central/` 目录同步到总服务器（scp/rsync 均可），清单即刻生效；
3. 各电脑节点 1 小时内（或重启时）自动完成更新；手机页出横幅，点按刷新即新版页面。
4. 节点接入总服务器：`central.txt` 写 `https://<公网IP>:443`，目录放 `autoupdate.on` 开关文件。
   演示/副实例加 `--no-update` 启动参数不参与自动更新。

### 实测记录（2026-12-23 本地模拟中央 8445）
- 2.1.0→2.1.1 自动更新成功：备份→覆盖→任务重启→健康 1s 通过→VERSION=2.1.1；
- 健康失败路径：自动回滚旧版并恢复服务（多次验证）；
- 坏 sha256 包：拒装，版本不动；
- 手机横幅中/英均实测显示，清理后自动消失；音频回归相关性 0.852 通过。

### 踩坑备忘
- Windows PowerShell 5.1 无 `-SkipCertificateCheck` → 健康检查改 curl.exe -k；
- 重命名运行中目录被进程工作目录锁拒绝 → 改原地覆盖+备份回滚；
- 回滚会把备份里的旧脚本盖回开发目录 → 修执行器前先停更新循环；
- detached 启动用 CREATE_NO_WINDOW（DETACHED_PROCESS 下 pwsh 秒退）。

## 十一、电脑端托盘客户端 + 手机弹框自适应（v2.2.0 / 页面构建 20261225）

### 1. 托盘客户端 `malink_tray.py`（PySide6）
- 常驻 Windows 右下角系统托盘（金色麦克风图标），**左键点一下 → 弹出本机二维码窗口**
  （电脑名 + 二维码 + 手机访问地址 + "打开手机页面 / 收起" 按钮），手机点 ＋ 一扫即自动添加并切换。
- 右键菜单：显示二维码 / 打开手机页面 / 退出。
- 服务未启动会自动拉起 `server.py`（8443）；再次双击快捷方式会唤醒已运行实例弹二维码（单实例，QLocalServer 唤醒）。
- 依赖：`python -m pip install PySide6-Essentials`（已装）。
- 图标：`malink.ico / malink.png`（金色麦克风）。
- 安装：双击 `安装客户端.bat`（或 `pwsh -File install_client.ps1`）→ 桌面快捷方式「Malink 客户端」+ 开机自启 + 立即启动。
- 说明：Win11 对新托盘图标默认折叠进 `^` 溢出区，第一次把它从 `^` 里拖到任务栏即可永久固定。

### 2. 手机端"添加电脑"弹框自适应修复
- 根因：`.sheet input` 未限宽 + `.row2 label{flex:1}` 缺 `min-width:0`，端口输入框按默认 size 撑出弹框。
- 修复：输入框 `display:block; width:100%; min-width:0; max-width:100%`；label `min-width:0`；
  IP 与端口 1.7:1 分配宽度；`.sheet` 改 `width:min(100%,360px)` + `max-height:calc(100dvh-32px)` 可滚动；
  overlay 留 16px 边距；`max-width:340px` 媒体查询收紧内边距；IP/端口输入加 `inputmode` 唤数字键盘。
- 实测：弹框宽度 360/300/270px 三档，IP、端口输入框右边界均在弹框内。扫码提示文案同步改为"扫电脑右下角 Malink 托盘图标弹出的二维码"。

## 十二、添加电脑两种方式：扫码 / IP 端口（v2.2.1 / 页面构建 20261226）

- 点切换条末尾的「＋」不再直接进扫码，而是弹出「添加电脑」面板，顶部两个分段标签：
  - **扫码添加**（默认）：打开后置摄像头，对准电脑右下角 Malink 托盘图标弹出的二维码，扫到即自动添加并切换（名称随码带入）。
  - **IP / 端口添加**：填电脑名称 + IP + 端口，点「添加」。
- 扫码页底部「改用 IP 地址添加」或直接点上方标签即可切换，弹框不关闭；摄像头不可用（无权限/无摄像头）时自动切到 IP 面板并提示。
- 切到 IP 面板或关闭弹框会立即停掉摄像头并释放。
- 自适应：分段标签 `flex:1 1 0; min-width:0`，IP/端口输入框沿用 `width:100%; min-width:0` 修复，360 / 300 / 270px 窄屏均不溢出。

## 十三、使用帮助顶部加作者邮箱（v2.2.2 / 页面构建 20261227）

- 手机端「使用帮助」展开后的第一行固定显示：作者邮箱：mazhihua0720@gmail.com（可点击直接发邮件）；英文界面为 Author email: mazhihua0720@gmail.com。

## 十四、使用帮助改为图文卡片（v2.2.3 / 页面构建 20261228）

- 「使用帮助」展开后不再是长段文字，改为：顶部作者邮箱 mazhihua0720@gmail.com（可点击），下面 5 张步骤图卡片，每张只配一句话：
  1. 点大按钮，允许麦克风（实机截图）
  2. 按住说话，松开即停（实机截图）
  3. 点电脑右下角托盘图标，弹出二维码（托盘图标 + 二维码窗口合成图）
  4. 手机点 ＋ → 扫码添加（添加电脑扫码面板截图）
  5. 电脑软件里麦克风选 CABLE Output（示意图）
- 图片放在 mic-link/help/step1~5.png，由 server.py 新增 `/help/<name>` 静态路由提供（仅允许 png/jpg/jpeg/webp，防目录穿越）。

## 十五、降噪链升级 + 信令/就近中继完善（配合 v2.2.3）

- 降噪滤镜链升级：RNNoise(arnndn) → 90Hz 高通 → 250Hz -1.2dB 去闷 → 3.2kHz +2.6dB 清晰度提升 → 8.5kHz +1.2dB 空气感 → 压缩器(-20dB/3.5:1/4ms/140ms/makeup 8dB) → 限幅(0.92)。
- 实测（test_voice.wav 叠加 -34dB 白噪）：输出底噪 -52.9dB（降噪约 19dB），语音响度 -18.8dB，峰值 0.92，无削波。
- central.py 明确为纯信令+更新下发：二进制媒体帧一律丢弃并计数（/api/nodes 可查 stats），新增 offer/answer/candidate/route/probe/bye 点对点信令转发。
- server.py：central_task 消费总服务器 nodes 广播；`/relay?to=ip:port` 支持中继跳板（双向透传）；relay_loop 直连失败 2 次后自动在局域网在线电脑+信令节点中实测 TCP 时延选最近中继（1 跳）；新增 `/api/route` 查看当前路由（直连/经由谁/时延）。已用 C 实例(8445) → B(8444) 实测透传链路 ping/pong 与 Opus 管道启动正常。

## 十六、Windows 各版本适配（v2.2.4）

新增 `wincompat.py`：启动时读注册表识别系统版本与级别（modern / legacy / unsupported），托盘客户端、安装脚本、服务启动都按版本走不同设置。

| 系统 | Build | 级别 | 托盘后端 | Python 建议 | 自启/防火墙 | 备注 |
| --- | --- | --- | --- | --- | --- | --- |
| Windows 7 SP1 | 7601 | legacy | pystray（自动降级） | 3.7/3.8（3.9+ 装不上） | 启动文件夹 + netsh（同命令） | 需 SP1；Qt6/PySide6 不支持；控制台 chcp 65001 + PYTHONUTF8=1；TLS 自签不校验证书 |
| Server 2008 R2 SP1 | 7601 | legacy | pystray | 3.7/3.8 | 同上 | 同上 |
| Windows 8 / 8.1 | 9200/9600 | legacy | pystray | 3.8 | 同上 | — |
| Server 2012 / 2012 R2 | 9200/9600 | legacy | pystray | 3.8 | 同上 | — |
| Windows 10 | 10240–19045 | modern | PySide6 | 3.10–3.13 | 启动文件夹 + netsh | 当前主用路径 |
| Server 2016 / 2019 | 14393/17763 | modern | PySide6 | 3.10–3.13 | 同上 | 服务器版无开始菜单启动项依赖，统一用启动文件夹 |
| Server 2022 / 2025 | 20348/26100 | modern | PySide6 | 3.10–3.13 | 同上 | — |
| Windows 11 | 22000+ | modern | PySide6 | 3.13（内置） | 同上 | 托盘图标可能在 ^ 折叠区，拖出固定 |
| Windows 12 / 更高 | >26100 | modern | PySide6 | 3.13+ | 同上 | 未知新 build 按 modern 处理 |

实现细节：
- `malink_tray.py`：PySide6 导入失败（Win7/8.1/2012）不崩溃，自动走 `run_pystray()`（pystray + Pillow）：左键/菜单「显示本机二维码」用默认浏览器打开 `/qr`，另有「打开手机页面」「退出」。
- `install_client.ps1`：先识别系统打印适配级别，找 pythonw，按版本提示；桌面 + 启动文件夹快捷方式；`netsh advfirewall` 自动放行 TCP 8443；UTF-8 BOM 保存，PowerShell 5.1（Win7 自带）中文不乱码。
- `安装客户端.bat`：有 pwsh 用 pwsh，没有（Win7/Server 默认只有 PowerShell 5.1）自动用 powershell.exe；统一 `PYTHONUTF8=1`、`chcp 65001`。
- `启动服务.bat`：内置 python 不存在时回退系统 `python`；`cd /d` 到脚本目录，避免 Win7 用「以管理员身份运行」时工作目录变 System32。
- `server.py` 启动即打印「系统适配: 名称 | build | 级别 | 托盘 | 自启」到日志。

验证状态（如实）：Win11 Build 26100 真机实测通过（modern / PySide6，tray.log 已记录）；Win7/2008R2/2012/8.1 的 legacy 降级与 PowerShell 5.1 安装脚本已写并做语法/编译检查，但尚未在真实旧系统机器上实测。

## 十七、通话不断线：多路径热备 + 主服务器兜底 + 多点信令转发（v2.2.5）

### 1. 多路径热备（make-before-break）
入口电脑转发给目标电脑时，同时保持两条链路在线：
- **主链路**：按优先级选 直连 → 就近中继（最多 3 个，实测 TCP 时延排序）→ 总服务器兜底；
- **热备链路**：始终提前连好下一条候选路径（不发音频，只发心跳保持在线）；
- 主链路进程被杀/断网：0.35s 应用层心跳 + 1.5s 无应答判定（进程被杀则 TCP 立即断开、毫秒级感知），立刻把热备升为主链路，发送 `takeover` 同步会话状态（编码/模式/是否按住）并**重放未确认的音频帧**，实现不丢话、不冷启动。
- 接收端 Opus 管道（ffmpeg 子进程）在连接断开后保留 2.5 秒热备，热备接管复用同一管道，避免切换瞬间重新启动 ffmpeg 造成断音；超时无人接管才释放。
- 重放窗口最多 100 帧（约 2 秒），接收端按序号去重，重复帧自动丢弃。

### 2. 总服务器兜底中继（主服务器只在最后兜底时才转发音频）
- 节点启动时与总服务器保持一条反向常连 `wss://<总服务器>/agent?id=<节点ID>`（跨网/NAT 也能由主服务器反向投递）；
- 总服务器新增 `/relay?to=<节点ID>`：把音频双向透传给该节点的常连通道；平时仍只做信令+更新，`audio_dropped` 统计不变，仅兜底时 `relay_sessions/relay_frames` 计数；
- 入口电脑的候选路由里自动加入「主服务器(兜底)」，只有直连和就近中继都不可用/都被杀时才会切过去。
- 节点需配置 `central.txt` 或 `--central https://总服务器:端口` 后生效（当前本机生产实例未配置总服务器地址，所以兜底路由暂未启用，属正常）。

### 3. 多点信令转发
总服务器 `/` 信令通道的 `to` 现在支持字符串或数组：`{"type":"route","to":["Y","Z"],"payload":...}` 会同时转发给多个节点，并回 `{"type":"signal_result","delivered":[...],"offline":[...]}`。新增呼叫类信令类型：`call/ring/accept/reject/hangup/state/switch`。

### 4. 新增观测接口
- `GET /api/route`：当前主链路 kind/via、热备链路 standby、候选 routes、累计切换次数 switches、切换日志 switch_log；
- `GET /api/stats`：接收端 owner/active/codec/mode、Opus 管道 frames/gaps/drops、最后收到的序号 rx_seq、接收帧数 rx_count。

### 5. 实测结果（Windows 11 本机，真实进程 + 真实 TLS WebSocket + 真实 Opus 帧，600 帧/12 秒）
| 场景 | 结果 |
| --- | --- |
| 主链路走中继C，发送到第 120 帧时强杀中继C → 应切直连 | 通过：切到直连（switches 1→2），B 收到唯一序号 0–599，Opus 写入 600 帧、缺口 0、重复 3 帧被去重 |
| 主链路走中继C，禁止直连，强杀中继C → 应切主服务器兜底 | 通过：切到主服务器(兜底)，B 经 central-agent 收到 0–599，Opus 写入 600 帧、缺口 0 |
| 总服务器多点信令 `to:["Y","Z","NOPE"]` | 通过：Y、Z 同时收到（from=X），X 收到 delivered=[Y,Z]、offline=[NOPE] |

说明与边界（如实）：
- 测试中"禁用直连/指定中继优先"用了测试参数 `--test-route=no-direct|relay-first|central-first|central-only`，生产默认不用这些参数；
- 实测只验证了「中继进程被杀」和「主服务器兜底链路」；**断电/拔网线这种无 FIN 的硬断**依赖 0.35s 心跳 + 1.5s 无应答判定，理论切换时间 ≤1.9s，未在真实拔网线环境实测；
- 总服务器兜底目前要求入口电脑能在总服务器 `nodes` 名单里匹配到目标节点的 ID（同一总服务器登记过的节点满足）；跨公网完全陌生网络还需公网测试服务器部署后再联调；
- 好友通话（双向语音、互扫二维码加好友）UI/业务层仍未开发，本轮完成的是底层传输的多路径热备与兜底能力，后续好友通话可直接复用。

## 十八、多端 APP 封装（v2.3.0 / 构建 20261229）
把"手机呼叫端 + 电脑接收端"封装成可直接安装使用的 APP，四端同一版本 2.3.0：

| 端 | 角色 | 产物 | 状态 |
| --- | --- | --- | --- |
| Windows 10/11/Server2016+ | 接收端 | `Malink.exe` 便携包（PyInstaller onedir，含托盘+服务+ffmpeg+RNNoise，免装 Python） | **已打包并实测** |
| Android 7.0+ | 呼叫端（手机麦） | `Malink-Android-2.3.0.apk`（70KB WebView 壳，原生配置页） | **已编译+签名**，未上真机 |
| macOS | 接收端 | `build_mac.sh` → `Malink.app` zip；GitHub Actions `build-apps` 可出包 | 工程/脚本已备，未在 Mac 实测 |
| iOS 15+ | 呼叫端（手机麦） | `packaging/ios/` Xcode 工程（XcodeGen）+ Actions 出未签名 IPA（Sideloadly 自签） | 工程已备，未在 Xcode 编译验证 |

### 1. 冻结打包适配（server.py / micpipe.py / malink_tray.py）
- `FROZEN = getattr(sys, "frozen", False)`；`BASE = sys._MEIPASS`（onedir 且 `--contents-directory .` 时即 exe 所在目录），与源码运行完全兼容；
- 冻结后 `NO_UPDATE = True`：APP 自身无法被 zip 蓝绿覆盖，关闭总服务器自更新；源码版仍走原更新通道；
- 托盘拉起服务：冻结时 `subprocess.Popen([sys.executable, "--server"])`；`malink_tray.run()` 见到 `--server` 就只跑服务；
- 虚拟声卡识别跨平台：`CABLE Input`(Windows) / `BlackHole` / `Loopback Audio` / `Soundflower`；macOS 优先 CoreAudio 宿主 API 设备；
- 新增客户端入口：`Malink.exe` 无参数=托盘（附二维码窗口），`Malink.exe --server [--port N] [--name X]`=只跑服务（同源码 `python server.py`）。

### 2. Windows 电脑端
- 构建：`pyinstaller --windowed --onedir --contents-directory . --name Malink ... malink_tray.py`（完整参数见 `packaging/windows/` 与打包记录；资源 index.html/jsqr.js/help/rnnoise.rnnn/malink.ico/VERSION/micpipe.py/wincompat.py 与 ffmpeg 一起入包）。
- 产物：`Malink-Windows-x64-2.3.0.zip`（解压后双击 `Malink.exe`；首次自动生成证书与日志在 exe 同目录）。
- 实测（本机 Win11 26100，8553 端口独立实例）：`/api/version` 200=2.3.0、`/`、`/qr.png`、`/help/step1.png`、`/api/pcs` 全部 200；用 80 帧真实 Opus 发到该实例，`/api/stats` 返回 `frames=80, gaps=0`，日志显示 `Opus 管道启动` → 内置 ffmpeg + RNNoise 在冻结包内正常工作。

### 3. Android 呼叫端（APK）
- `packaging/android/`：`AndroidManifest.xml`（minSdk 24 / targetSdk 34；INTERNET、RECORD_AUDIO、CAMERA）、`MainActivity.java`（程序化 UI，无 XML 布局）、`build_android.ps1`（aapt2 → javac → d8 → zipalign → apksigner，不依赖 Gradle）。
- 功能：首启原生配置页填电脑地址→记住并加载 `https://IP:8443/`；WebView 放行自签证书、授予麦克风/相机；返回键回配置页改地址。
- 校验：`apksigner verify` 通过（证书 CN=Malink，SHA-256 c8224ab8…），`aapt2 dump badging` 显示 `com.malink.app` `versionName='2.3.0'` `sdkVersion 24` `targetSdk 34`。
- 未实机测试（本机无 Android 设备/模拟器）；若个别机型 WebView 内 wss 握手仍被证书校验拦截，属已知风险点，需真机日志再定（备选：APP 内改为信任用户证书或走 http 降级）。

### 4. 苹果端
- macOS：`packaging/macos/build_mac.sh`（PyInstaller `--windowed --onedir` + `ditto` 成 zip）+ `requirements-macos.txt`；虚拟声卡用 BlackHole 2ch。
- iOS：`packaging/ios/project.yml`（XcodeGen）+ `Malink/AppDelegate.swift`、`ViewController.swift`（WKWebView + 原生配置页 + `didReceive challenge` 信任自签 + `requestMediaCapturePermissionFor` 授权麦克风/相机 + ATS 允许）。
- CI：工作流模板在 `packaging/ci/build-apps.yml`（workflow_dispatch）：macos job 出 `Malink-macOS-2.3.0.zip`，ios job 出 `Malink-iOS-2.3.0-unsigned.ipa`。本机 gh token 只有 repo 权限、无 workflow 权限，推不进 `.github/workflows/`；用 GitHub 网页 Actions→New workflow 粘贴该文件，或 `gh auth refresh -s workflow` 后再提交到 `.github/workflows/build-apps.yml`。
- 如实边界：Windows 上不能编译/签名苹果程序；macOS 与 iOS 均未在本机编译验证；iOS 长期安装需 Apple Developer 账号上 App Store/TestFlight，自签只能 7 天。

### 5. 手机端为什么是 WebView 壳
说话、Opus、降噪、切换电脑等逻辑都在电脑端下发的 `index.html`，APP 只做：记地址、放证书、给权限、全屏承载。电脑端页面升级后，手机 APP 无需重装即同步。

## 十九、管理后台 + 收费系统预留（v2.4.0）

管理后台和总服务器 `central/central.py` 跑在**同一个进程**里，以后买一台公网服务器，放上去就是一个入口管整套系统：
- 管理后台：`https://<服务器IP>:4443/admin`（默认管理员 `admin` / `malink2026`，登录后请立即到「系统设置」改密码）
- 信令 / 更新 / 兜底中继：`https://<服务器IP>:443/`（原功能不变）
- 所有数据都在同目录 `admin_store.json`（管理员、套餐、授权、激活码、订单、设备登记），已加入 .gitignore，不会进仓库

### 1. 功能板块
| 板块 | 作用 |
|---|---|
| 概览 | 在线电脑数、反向通道、累计登记设备、有效授权、订单与累计收款、中继会话/转发帧/信令数、版本分布、最近日志 |
| 电脑节点 | 每台电脑在线状态、名称、设备号 did、IP:端口、版本、最近在线；可备注、一键授权 |
| 授权 · 年费 | 按电脑的年费授权：套餐、开始、到期、剩余天数、状态；可续一年 / 停用 / 启用 |
| 套餐价格 | 年付套餐的名称、价格、天数、说明、上下架（默认：标准版 · 年付 ¥99 / 365 天，价格随时改） |
| 激活码 | 批量生成 `ML-XXXX-XXXX-XXXX`，一码一机，付款后发给用户激活；可作废 |
| 订单 | 下单记录；支付未接入时可「确认收款」→ 自动发放一年授权 |
| 版本发布 | 改 manifest.json 的版本号 / 包地址 / sha256（填 auto 自动计算），并列出 pkg 里的安装包 |
| 系统设置 | **收费校验开关**、支付渠道预留、默认套餐、试用天数、支付链接模板、免费期文案、Webhook 密钥、改管理员密码 |
| 运行日志 | 最近 400 条后台与总服务器事件 |

### 2. 收费核心点（管哪个接口、哪个板块）
**按「电脑（接收端）」按年授权：一台电脑一个授权，手机端不限数量接入。**
- 每台电脑的 `server.py` 启动即生成稳定设备号 `did`（Windows 取 MachineGuid，macOS 取 IOPlatformUUID，Linux 取 /etc/machine-id；保存在用户目录 `device_id.txt`，换网络、升级都不变），登记总服务器时一并上报。
- 现在是免费期：`收费校验开关 = 关`。所有设备放行，`/api/license/status` 返回 `{billing_enabled:false, status:"free"}`，**前端/手机端不显示任何收费内容**，后台只默默记录设备增长。
- 以后开始收费：后台「系统设置」勾上「开启收费校验」即生效，不用改代码：
  - 节点登记回执、`/api/license/status` 会把未授权 / 过期 / 停用设备标成 `unlicensed` / `expired` / `disabled`；
  - 总服务器兜底中继 `/relay?to=<节点>` 对这类目标电脑直接拒绝：先下发 `{"type":"license",...}` 提示，再以关闭码 `4403` 断开；
  - 到期自动变 `expired`；在后台「续一年」或用激活码/下单支付后，从原到期日顺延 365 天。

### 3. 收费系统预留接口（后期接微信/支付宝时用）
| 接口 | 说明 |
|---|---|
| `GET /api/license/status?did=<设备号>` | 查授权：`billing_enabled / status(free\|active\|expired\|unlicensed\|disabled) / plan_name / expire_at / days_left / message` |
| `GET /api/billing/plans` | 在售年费套餐列表（价格由后台配置） |
| `POST /api/license/activate` `{did, code}` | 激活码激活，一码一机 |
| `POST /api/billing/order` `{did, plan_id}` | 下单，返回订单号 + 支付占位（`provider=none` 无真实支付链接；配置 `pay_url` 模板后返回收款链接） |
| `POST /api/billing/webhook` | 支付平台回调：请求头 `X-Malink-Sign: hex(HMAC-SHA256(webhook_secret, body))`；`event=order.paid` → 订单置已支付并自动发放一年授权 |
| 后台接口 `/api/admin/*` | login / logout / overview / nodes / plans / licenses(grant, revoke) / codes / orders(create, paid) / settings / password / manifest / logs；除 login 外都要 `Authorization: Bearer <token>` |

### 4. 本地预览与公网部署
- 本机预览：双击 `central/启动管理后台-本地预览.bat`，浏览器打开 `https://127.0.0.1:8444/admin`（自签证书点「继续访问」）。
- 买了公网服务器后：把 `central/` 目录传上去，root 执行 `bash deploy_central.sh <公网IP> 443 4443`，一个 systemd 服务同时带起信令 + 管理后台，并自动放行 443 / 4443 端口。
- 自测记录（隔离副本 18777/18778 端口，27 项全部通过）：免费期放行、开启收费后未授权设备 `/relay` 被拒 4403、手动授权一年后状态 active 且中继透传正常、激活码一码一机、下单 → webhook 验签失败 401 → 验签成功自动入账发授权、停用后拒绝、关开关恢复免费、改密码校验、版本清单读取。
