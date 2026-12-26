# Windows 语音路由框架说明书

`voice_router.py` 是 MALIVE 的可选实验模块：它从 `CABLE Output` 监听唤醒词，把对应应用切到前台，并尝试触发该应用的语音输入，或者给终端/CLI 发送 Windows 系统听写快捷键。

> 它不是官方 RPA 插件，也不能保证所有 AI 客户端、所有窗口版本、所有终端会话都稳定可用。桌面软件改版、DPI、管理员权限、焦点、系统听写语言和麦克风占用都会影响结果。

---

## 1. 它的工作流程

```mermaid
sequenceDiagram
    participant Phone as 手机/虚拟麦克风
    participant Audio as CABLE Output
    participant KWS as 本地关键词识别
    participant Router as voice_router.py
    participant Win as Windows 窗口/进程
    participant App as 目标应用

    Phone->>Audio: 传输说话音频
    Audio->>KWS: 16kHz 音频流
    KWS->>Router: 命中“豆包/Codex/终端”等标签
    Router->>Win: 查找窗口、进程命令行和子进程
    alt 应用未运行
        Router->>Win: 按 launch/launch_args 启动
    end
    Router->>Win: 恢复、置前、等待焦点稳定
    alt 图形应用
        Router->>App: UIA 查找麦克风控件或点击校准坐标
    else 终端/CLI/输入框
        Router->>App: 发送 Win+H 系统听写
    end
```

核心设计：

- **本地识别**：唤醒词使用 `sherpa-onnx` 离线 KWS 模型，不依赖云端语音识别。
- **单工作线程**：同一时间只执行一个窗口切换动作，避免连续唤醒时鼠标和焦点乱跳。
- **冷却时间**：同一应用 2 秒内重复命中会被忽略。
- **两类动作**：
  - `mic`：点击图形应用自己的麦克风/语音按钮。
  - `dictation`：发送 `Win+H`，适合终端、CLI、编辑器和没有统一麦克风按钮的界面。
- **可覆盖配置**：内置默认应用表，`voice_apps.json` 可新增应用、覆盖匹配规则和坐标。

---

## 2. 文件说明

```text
mic-link/
├─ voice_router.py          # 主程序：KWS、窗口发现、启动、点击、听写、CLI
├─ voice_keywords.txt      # 唤醒词 token 和命中后的标签
├─ voice_apps.example.json # 配置模板
├─ voice_apps.json         # 本机真实配置/校准结果，不提交公开仓库
├─ voice_router.log        # 运行日志，不提交
└─ requirements-voice.txt  # 可选依赖
```

`voice_apps.json` 会在以下情况生成或更新：

- 使用 `--calibrate <app_key>` 保存鼠标坐标。
- 手动复制 `voice_apps.example.json` 为 `voice_apps.json` 后编辑。

---

## 3. 安装依赖和模型

建议使用 Python 3.11–3.13，并安装：

```powershell
cd mic-link
python -m pip install -r requirements-voice.txt
```

依赖包括：

- `sherpa-onnx`：本地关键词识别。
- `sounddevice`、`numpy`：读取虚拟声卡和音频重采样。
- `pywinauto`：Windows UIA 控件查找。
- `psutil`：进程、命令行和子进程识别。

需要自行准备 KWS 模型，例如：

```text
sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01
```

程序默认会在类似下面的目录查找：

```text
C:\Users\<用户名>\tools\kws\sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01
```

如果模型放在其他位置，用环境变量指定：

```powershell
$env:MALINK_KWS_DIR = "D:\models\sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
python voice_router.py --doctor
```

模型目录中需要有：

- `tokens.txt`
- `encoder-epoch-12*.int8.onnx`
- `decoder-epoch-12*.int8.onnx`
- `joiner-epoch-12*.int8.onnx`

---

## 4. 常用命令

所有命令都在 `mic-link` 目录执行。

### 4.1 只读自检

```powershell
python voice_router.py --doctor
```

检查内容：

- Python、系统版本和是否管理员权限。
- KWS 模型文件和唤醒词文件。
- 默认输入设备与所有 `CABLE Output` 设备。
- 开始菜单/UWP 应用缓存。
- 当前已配置应用是否能匹配到窗口。

该命令不会主动发送 `Win+H`，也不会点击麦克风。

### 4.2 查看应用和启动入口

```powershell
# 使用 24 小时内的开始菜单缓存
python voice_router.py --list

# 强制重新扫描开始菜单和 UWP 应用
python voice_router.py --list --discover
```

### 4.3 测试动作

```powershell
# 立即聚焦终端并发送 Win+H
python voice_router.py --test terminal

# 立即聚焦豆包并尝试点击语音按钮
python voice_router.py --test doubao
```

`--test` 是真实动作，会切换窗口、移动鼠标、点击按钮或发送系统快捷键。执行前请保存正在输入的内容，避免焦点落在错误窗口。

### 4.4 校准图形应用按钮

```powershell
python voice_router.py --calibrate doubao --seconds 8
```

操作方法：

1. 命令会尝试打开或聚焦目标应用。
2. 倒计时内把鼠标移动到麦克风按钮上，**不要点击**。
3. 倒计时结束时记录鼠标相对窗口的比例坐标。
4. 坐标写入本机 `voice_apps.json`。

更换显示器分辨率、窗口布局、客户端版本或按钮位置后，需要重新校准。

### 4.5 启动常驻监听

前台调试：

```powershell
python voice_router.py
```

无控制台后台运行：

```powershell
pythonw voice_router.py
```

开机自启可把快捷方式放入 `shell:startup`，目标类似：

```text
"C:\Path\To\pythonw.exe" "C:\Path\To\mic-link\voice_router.py"
```

建议“起始位置”设置为 `mic-link` 目录。

---

## 5. 唤醒词文件怎么写

`voice_keywords.txt` 使用的是模型 `tokens.txt` 中的 token，而不是任意汉字原文。当前中文模型通常把汉字拆成声母、韵母等 token。

示例格式：

```text
d òu b āo @豆包
q iān w èn @千问
k ē d é k è s ī @codex
zh ōng d uān @终端
t īng x iě @听写
```

规则：

- `@` 后面的内容是识别结果标签。
- 标签需要能在 `DEFAULT_KEYMAP` 或 `voice_apps.json` 的 `keymap` 中映射到应用 key。
- 新增中文唤醒词前，要确认每个 token 都存在于模型的 `tokens.txt`。
- 英文品牌名当前可能使用中文近似发音 token，而不是直接写英文字母。
- 唤醒词不是越多越好；相似发音、过短词和日常高频词可能增加误唤醒。

修改唤醒词后必须重启 `voice_router.py`。

---

## 6. `voice_apps.json` 配置说明

复制模板：

```powershell
Copy-Item voice_apps.example.json voice_apps.json
```

完整结构：

```json
{
  "apps": {
    "app_key": {
      "name": "显示名称",
      "procs": ["app.exe"],
      "title_kw": ["窗口标题关键词"],
      "match": {
        "title_any": ["标题命中任意词"],
        "title_all": ["标题必须同时包含这些词"],
        "title_exclude": ["标题包含这些词时排除"],
        "cmd_any": ["命令行命中任意词"],
        "cmd_all": ["命令行必须同时包含这些词"],
        "cmd_exclude": ["命令行包含这些词时排除"]
      },
      "require_specific": false,
      "start_names": ["开始菜单应用名"],
      "launch": "C:\\Path\\To\\app.exe",
      "launch_args": ["--arg"],
      "fallback_launch": "wt.exe",
      "fallback_launch_args": ["cmd", "/k", "mycli"],
      "action": "mic",
      "mic": ["frac", 0.8, 0.9],
      "fallback_frac": [0.5, 0.9],
      "uia_detect": true,
      "uia_keywords": ["语音输入", "麦克风"],
      "dictation": "win_h",
      "focus_delay": 0.5
    }
  },
  "keymap": {
    "唤醒标签": "app_key"
  }
}
```

### 6.1 字段表

| 字段 | 说明 |
|---|---|
| `name` | 日志和命令行中显示的应用名称。 |
| `procs` | 窗口所属进程名，不区分大小写。 |
| `title_kw` | 旧版标题任意命中词，等价于 `match.title_any` 的简写。 |
| `match.title_any` | 标题命中任意一个词即可。 |
| `match.title_all` | 标题必须同时包含所有词。 |
| `match.title_exclude` | 标题命中任意排除词时跳过该窗口。 |
| `match.cmd_any` | 进程或子进程命令行命中任意词。 |
| `match.cmd_all` | 命令行必须包含所有词。 |
| `match.cmd_exclude` | 命令行命中排除词时跳过。 |
| `require_specific` | 对 `cmd.exe`、`WindowsTerminal.exe` 等通用宿主设为 `true`，只有标题或命令行能证明是目标 CLI 时才聚焦。 |
| `start_names` | 未运行时在开始菜单/UWP 列表中查找的名称。 |
| `launch` | 首选启动目标，可以是 exe、lnk、`shell:AppsFolder\...`。 |
| `launch_args` | 启动参数数组。 |
| `fallback_launch` | 首选启动失败后的备用程序。 |
| `fallback_launch_args` | 备用启动参数。 |
| `action` | `mic` 或 `dictation`。 |
| `mic` | 专用定位规则，如 `["frac", x, y]` 或 `["uia", rightOffset, bottomOffset]`。 |
| `fallback_frac` | 专用 UIA 定位失败后的比例坐标。 |
| `uia_detect` | 是否启用通用 UIA 语音控件识别，默认 `true`。 |
| `uia_keywords` | 额外的控件名/AutomationId 关键词。 |
| `dictation` | 听写动作，目前支持 `win_h`。 |
| `focus_delay` | 置前后等待界面稳定的秒数。 |

### 6.2 窗口评分规则

程序会综合以下因素选择最可能的窗口：

- 进程精确命中。
- 标题关键词长度和命中情况。
- 命令行/子进程关键词。
- 窗口面积。
- 最小化状态。
- 排除词和 `title_all`、`cmd_all` 条件。

对于 Codex、Claude Code 这类运行在终端里的程序，建议使用 `require_specific: true`，避免把任意 PowerShell 窗口当成目标。

---

## 7. 适配一个新的图形 AI 应用

以一个名为 `myai` 的客户端为例。

### 7.1 找到窗口和启动入口

先打开应用，然后执行：

```powershell
python voice_router.py --list --discover
```

记录：

- 进程名，例如 `myai.exe`。
- 窗口标题，例如 `My AI`。
- 开始菜单名称或安装路径。

### 7.2 写入本机配置

编辑 `voice_apps.json`：

```json
{
  "apps": {
    "myai": {
      "name": "My AI",
      "procs": ["myai.exe"],
      "title_kw": ["My AI"],
      "start_names": ["My AI"],
      "launch": "C:\\Program Files\\MyAI\\myai.exe",
      "action": "mic",
      "uia_detect": true,
      "uia_keywords": ["语音输入", "麦克风"],
      "mic": ["frac", 0.8, 0.92]
    }
  },
  "keymap": {
    "我的助手": "myai"
  }
}
```

如果使用开始菜单 UWP 应用，也可以把 `launch` 写成下面这种启动目标字符串：

```text
shell:AppsFolder\<应用AUMID>
```

AUMID 可通过 `--discover` 扫描结果或 Windows `Get-StartApps` 查看。

### 7.3 校准按钮

如果 UIA 找不到按钮，执行：

```powershell
python voice_router.py --calibrate myai --seconds 8
```

校准结果会覆盖或补充 `mic` 坐标。

### 7.4 测试

```powershell
python voice_router.py --test myai
```

确认：

1. 应用被置前。
2. 鼠标移动到正确按钮。
3. 点击后进入录音状态，而不是打开发送、设置或通话窗口。
4. 对着手机说话后，文字真正进入输入框。

### 7.5 增加语音唤醒标签

`keymap` 只能把“识别结果标签”映射到应用，不能自动让 KWS 模型认识新词语。

还需要在 `voice_keywords.txt` 增加模型支持的 token 行，例如：

```text
<声母韵母 token> @我的助手
```

然后重启程序。若没有现成 token 或不确定发音拆分，优先使用模型已支持的唤醒词，或引入支持自定义文本的其他识别方案。

---

## 8. 适配 Codex、Claude Code 和终端工具

终端、CLI、VS Code、Cursor 等界面通常没有统一的麦克风按钮，推荐使用系统听写：

```json
{
  "apps": {
    "mycli": {
      "name": "My CLI",
      "procs": [
        "windowsterminal.exe",
        "powershell.exe",
        "pwsh.exe",
        "cmd.exe",
        "code.exe"
      ],
      "match": {
        "title_any": ["mycli"],
        "cmd_any": ["mycli"],
        "cmd_exclude": ["other-cli"]
      },
      "require_specific": true,
      "launch": "cmd.exe",
      "launch_args": ["/k", "mycli"],
      "action": "dictation",
      "dictation": "win_h",
      "focus_delay": 0.7
    }
  }
}
```

注意：

- `cmd /k mycli` 会保留终端窗口并执行 CLI。
- 如果命令是 npm 全局安装的 `.cmd`，通常需要通过 `cmd.exe /k` 或完整路径启动。
- 多个终端同时运行时，命令行、子进程和窗口标题可能相同；必要时增加工作目录、会话标题或更具体的排除词。
- `Win+H` 把文字输入当前拥有键盘焦点的位置，因此终端里的光标必须停在可输入提示符或编辑器输入框。

---

## 9. UIA 自动找按钮的规则

程序会遍历目标窗口的 UIA 控件，并根据以下信息评分：

- 控件名称 `Name`。
- `AutomationId`。
- 控件类型，例如 `Button`。
- 控件尺寸是否像图标按钮。
- 是否包含“语音输入、麦克风、听写、voice、mic、dictation”等词。
- 是否属于设置、音量、通话、关闭、取消、搜索等应排除控件。

以下情况可能找不到或找错：

- 客户端使用自绘 Canvas，没有暴露 UIA 名称。
- 麦克风和“语音通话”“扬声器”“音量设置”共用相似文案。
- 当前已经处于录音状态，同一个按钮变成“停止”或“发送”。
- 控件尺寸异常，或整个输入容器被误识别为按钮。

找不到时会使用 `mic` 比例坐标或 `fallback_frac`。如果自动识别点错，可在 `voice_apps.json` 中对该应用设置：

```text
"uia_detect": false
```

然后只使用校准坐标。

---

## 10. 排障清单

### 10.1 说唤醒词没有日志

查看 `voice_router.log`，并运行：

```powershell
python voice_router.py --doctor
```

依次检查：

1. `CABLE Output` 是否存在，程序是否选择了正确采样率的设备。
2. 手机是否仍在发送音频，页面是否保持连接。
3. 手机是否使用“按住说话”，唤醒词是否发生在松手之后。
4. `voice_keywords.txt` 的 token 是否都存在于 `tokens.txt`。
5. 唤醒词阈值是否过高；可在代码中调整 `keywords_threshold` 和 `keywords_score`，但不要为了召回率把误唤醒调得过高。

### 10.2 日志显示命中，但窗口不对

运行 `--doctor` 查看匹配原因，然后收紧：

- `match.title_any`
- `match.cmd_any`
- `match.title_exclude`
- `match.cmd_exclude`
- `require_specific`

尤其在多个终端、多个 VS Code 窗口或多个 CLI 会话并存时，不能只依赖 `cmd.exe`、`windowsterminal.exe` 进程名。

### 10.3 窗口置前了，但点击位置不对

1. 确认窗口没有运行在不同缩放比例或不同分辨率的显示器上。
2. 使用 `--calibrate` 重新采集。
3. 若 UIA 找到错误控件，设置 `"uia_detect": false`。
4. 客户端更新后重新校准。

### 10.4 点击后没有开始录音

可能原因：

- 点到了输入框、发送按钮或语音通话入口，而不是麦克风。
- 应用弹出了权限、更新、登录或麦克风选择窗口。
- 应用当前正在录音，再次点击变成停止。
- 目标应用没有选择 `CABLE Output` 作为输入设备。
- Windows 麦克风隐私设置禁止桌面应用访问。

### 10.5 Codex/Claude/终端没有出现听写框

检查：

1. 目标窗口是否真的获得键盘焦点。
2. Windows 听写功能和系统语音设置是否可用。
3. 当前听写语言是否支持中文或英文。
4. 终端是否以管理员身份运行；如果是，`voice_router.py` 也需要以相同或更高权限运行。
5. 远程桌面、特殊终端或全屏 TUI 是否拦截了 `Win+H`。
6. 光标是否位于可输入位置。

### 10.6 管理员权限问题

Windows 的 UIPI 权限隔离可能阻止普通权限进程向管理员窗口发送输入。若目标应用长期以管理员身份运行，可以：

- 用管理员身份启动 `voice_router.py`。
- 或避免日常 AI 工具使用管理员权限运行。

只在可信本机环境中使用管理员常驻脚本。

### 10.7 重复触发

程序已有 2 秒冷却和单工作线程。如果仍重复动作：

- 缩短唤醒词语音长度或更换误唤醒更高的词。
- 检查是否有多个 `voice_router.py` 进程同时运行。
- 开机启动项和手动启动是否重复。

查询进程：

```powershell
Get-CimInstance Win32_Process |
  Where-Object CommandLine -like '*voice_router.py*' |
  Select-Object ProcessId, Name, CommandLine
```

---

## 11. 二次开发建议

建议优先扩展以下位置：

| 需求 | 函数/配置 |
|---|---|
| 新增默认应用 | `DEFAULT_APPS` |
| 新增默认唤醒映射 | `DEFAULT_KEYMAP` |
| 修改窗口评分 | `score_window()` |
| 读取进程命令行和子进程 | `_proc_context()` |
| 修改启动参数 | `resolve_launch_spec()`、`launch_target()` |
| 修改 UIA 控件评分 | `_uia_generic_mic_point()` |
| 修改点击兜底位置 | `resolve_mic_point()` |
| 修改听写快捷键 | `send_win_h_dictation()` |
| 修改 KWS 阈值和音频重采样 | `load_kws()`、`main()` |
| 新增 CLI 诊断项 | `doctor()` |

提交代码前执行：

```powershell
python -m py_compile voice_router.py
python voice_router.py --doctor
```

如果改动了窗口匹配规则，建议额外用假标题、进程名和命令行做评分函数验证，避免只能靠真人说话复现。

---

## 12. 验收记录模板

适配一个新应用时，建议记录：

```text
应用名称和版本：
Windows 版本和缩放比例：
进程名：
窗口标题特征：
启动入口/AUMID：
动作类型：mic / dictation
UIA 控件名或 AutomationId：
校准比例坐标：
唤醒词和识别日志：
是否成功置前：
是否进入录音/听写状态：
文字是否落入目标输入框：
失败截图或日志：
已知问题：
```

只有“窗口置前、按钮被点击、进入录音态、语音转文字落框”全部通过，才建议把该应用标记为已验证；否则应标记为 `partial`、`coordinate-only`、`fallback` 或 `experimental`。
