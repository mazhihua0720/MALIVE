# -*- coding: utf-8 -*-
"""
Malink 语音调度器（voice_router.py）
常开监听电脑虚拟麦克风（VB-Cable CABLE Output），听到唤醒词后自动：
  1. 把对应的 AI 客户端窗口切到前台（没打开就启动它）
  2. 点开它的“语音输入”小麦克风按钮
之后直接说话即可，内容会被该客户端录成文字。

唤醒词（可在 voice_keywords.txt 里自定义）：
  “豆包”      → 豆包桌面端
  “千问”/“通义” → 千问客户端
  “workbuddy”/“伙伴” → WorkBuddy

依赖：sherpa-onnx（本地离线关键词识别）、sounddevice、numpy、pywinauto（可选）
模型：sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01
      默认放在 C:\\Users\\Administrator\\tools\\kws\\ 下，可用环境变量 MALINK_KWS_DIR 覆盖
"""
import argparse
import ctypes
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from logging.handlers import RotatingFileHandler

import numpy as np
import sounddevice as sd

BASE = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(BASE, "voice_router.log")
KW_FILE = os.path.join(BASE, "voice_keywords.txt")
USER_APPS_FILE = os.path.join(BASE, "voice_apps.json")
DISCOVERY_CACHE = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
    "MALIVE", "start_apps_cache.json",
)
DEFAULT_KWS_DIR = r"C:\Users\Administrator\tools\kws\sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01"
KWS_DIR = os.environ.get("MALINK_KWS_DIR") or DEFAULT_KWS_DIR

user32 = ctypes.windll.user32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

def hide_console_window():
    """隐藏本进程附带的控制台黑窗，保留语音调度功能在后台运行。"""
    if sys.platform != "win32" or "--console" in sys.argv:
        return
    try:
        hwnd = user32.GetConsoleWindow()
        if hwnd:
            user32.ShowWindow(hwnd, 0)   # SW_HIDE
    except Exception:
        pass


log = logging.getLogger("voice_router")
log.setLevel(logging.INFO)
_h = RotatingFileHandler(LOG_PATH, maxBytes=1024 * 512, backupCount=2, encoding="utf-8")
_h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
log.addHandler(_h)
_sh = logging.StreamHandler(sys.stdout)
_sh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
log.addHandler(_sh)

# ---------------------------------------------------------------- 应用配置
# action:
#   mic       —— 置前后点击应用自己的麦克风/语音按钮
#   dictation —— 置前后发送系统听写快捷键（适合终端、CLI、无麦克风按钮的输入框）
# mic: ("frac", x, y) 相对窗口矩形比例；("uia", 右缩进, 底缩进) 依据豆包输入容器定位
DEFAULT_APPS = {
    "doubao": {
        "name": "豆包",
        "procs": ["doubao.exe"],
        "title_kw": ["豆包"],
        "start_names": ["豆包", "Doubao"],
        "launch": r"shell:AppsFolder\Doubao.ChatApp",
        "action": "mic",
        "mic": ["uia", 30, 24],
        "fallback_frac": [0.4716, 0.9485],
        "verified": "partial",
    },
    "qianwen": {
        "name": "千问",
        "procs": ["qianwen.exe"],
        "title_kw": ["千问", "Qianwen", "通义"],
        "start_names": ["千问", "Qianwen", "通义"],
        "launch": r"shell:AppsFolder\Qianwen",
        "action": "mic",
        "mic": ["frac", 0.7266, 0.5329],
        "verified": "coordinate-only",
    },
    "workbuddy": {
        "name": "WorkBuddy",
        "procs": ["workbuddy-app.exe", "workbuddy.exe"],
        "title_kw": ["WorkBuddy"],
        "start_names": ["WorkBuddy"],
        "launch": r"shell:AppsFolder\WorkBuddy.WorkBuddy",
        "action": "mic",
        "mic": ["frac", 0.8963, 0.4944],
        "verified": "coordinate-only",
    },
    "codex": {
        "name": "Codex / 终端听写",
        "procs": ["windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "code.exe", "codex.exe"],
        "title_kw": ["codex"],
        "match": {
            "title_any": ["codex"],
            "cmd_any": ["codex", "@openai/codex"],
            "cmd_exclude": ["claude"],
        },
        "require_specific": True,
        "start_names": ["Terminal", "Windows Terminal", "PowerShell"],
        "launch": "cmd.exe",
        "launch_args": ["/k", "codex"],
        "fallback_launch": "wt.exe",
        "fallback_launch_args": ["cmd", "/k", "codex"],
        "action": "dictation",
        "dictation": "win_h",
        "focus_delay": 0.7,
        "verified": "fallback",
    },
    "claude_code": {
        "name": "Claude Code / 终端听写",
        "procs": ["windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "code.exe", "claude.exe"],
        "title_kw": ["claude"],
        "match": {
            "title_any": ["claude"],
            "cmd_any": ["claude", "@anthropic-ai/claude-code"],
            "cmd_exclude": ["codex"],
        },
        "require_specific": True,
        "start_names": ["Terminal", "Windows Terminal", "PowerShell"],
        "launch": "cmd.exe",
        "launch_args": ["/k", "claude"],
        "fallback_launch": "wt.exe",
        "fallback_launch_args": ["cmd", "/k", "claude"],
        "action": "dictation",
        "dictation": "win_h",
        "focus_delay": 0.7,
        "verified": "fallback",
    },
    "terminal": {
        "name": "终端听写",
        "procs": ["windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe"],
        "title_kw": ["powershell", "terminal", "命令提示符", "cmd"],
        "start_names": ["Terminal", "Windows Terminal", "PowerShell", "命令提示符"],
        "launch": "wt.exe",
        "fallback_launch": "powershell.exe",
        "action": "dictation",
        "dictation": "win_h",
        "verified": "fallback",
    },
    "vscode_voice": {
        "name": "VS Code / 输入框听写",
        "procs": ["code.exe"],
        "title_kw": ["visual studio code", "vs code"],
        "start_names": ["Visual Studio Code"],
        "launch": "code.exe",
        "action": "dictation",
        "dictation": "win_h",
        "verified": "fallback",
    },
    "cursor_voice": {
        "name": "Cursor / 输入框听写",
        "procs": ["cursor.exe"],
        "title_kw": ["cursor"],
        "start_names": ["Cursor"],
        "launch": "cursor.exe",
        "action": "dictation",
        "dictation": "win_h",
        "verified": "fallback",
    },
    "dictation": {
        "name": "当前窗口听写",
        "procs": [],
        "title_kw": [],
        "launch": "",
        "action": "dictation",
        "dictation": "win_h",
        "verified": "fallback",
    },
}

# 唤醒词标签 → 应用 key
DEFAULT_KEYMAP = {
    "豆包": "doubao",
    "千问": "qianwen",
    "通义": "qianwen",
    "workbuddy": "workbuddy",
    "伙伴": "workbuddy",
    "codex": "codex",
    "科德克斯": "codex",
    "claude": "claude_code",
    "克劳德": "claude_code",
    "终端": "terminal",
    "听写": "dictation",
}


def _deep_merge(base, override):
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_user_config():
    try:
        with open(USER_APPS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("配置根节点必须是对象")
        return data
    except FileNotFoundError:
        return {}
    except Exception as e:
        log.warning("读取 %s 失败，使用默认配置：%s", USER_APPS_FILE, e)
        return {}


def save_user_config(data):
    tmp = USER_APPS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, USER_APPS_FILE)


_USER_CONFIG = load_user_config()
APPS = _deep_merge(DEFAULT_APPS, _USER_CONFIG.get("apps", {}))
KEYMAP = dict(DEFAULT_KEYMAP)
KEYMAP.update(_USER_CONFIG.get("keymap", {}))

SW_RESTORE = 9
SW_SHOW = 5
VK_MENU = 0x12
VK_LWIN = 0x5B
VK_H = 0x48
KEYEVENTF_KEYUP = 0x2
MOUSEEVENTF_LEFTDOWN = 0x2
MOUSEEVENTF_LEFTUP = 0x4


# ---------------------------------------------------------------- Win32 工具
def _proc_name(pid):
    try:
        import psutil
        return psutil.Process(pid).name().lower()
    except Exception:
        return ""


_PROC_CTX_CACHE = {}


def _proc_context(pid):
    """返回窗口所属进程及子进程的名称、命令行，用于区分多个终端里的 CLI。"""
    now = time.time()
    cached = _PROC_CTX_CACHE.get(pid)
    if cached and now - cached[0] < 1.0:
        return cached[1], cached[2]

    name = _proc_name(pid)
    parts = []
    try:
        import psutil
        proc = psutil.Process(pid)
        try:
            parts.append(" ".join(proc.cmdline()))
        except Exception:
            pass
        try:
            for child in proc.children(recursive=True):
                try:
                    parts.append(child.name())
                    parts.append(" ".join(child.cmdline()))
                except Exception:
                    continue
        except Exception:
            pass
    except Exception:
        pass

    cmdline = " ".join(parts).lower()
    if len(_PROC_CTX_CACHE) > 256:
        _PROC_CTX_CACHE.clear()
    _PROC_CTX_CACHE[pid] = (now, name, cmdline)
    return name, cmdline


def _longest_hit(text, keywords):
    hit = ""
    for raw in keywords or []:
        kw = str(raw or "").strip().lower()
        if kw and kw in text and len(kw) > len(hit):
            hit = kw
    return hit


def _all_hit(text, keywords):
    return all(str(raw or "").strip().lower() in text for raw in (keywords or []) if str(raw or "").strip())


def enum_windows():
    """返回 [(hwnd, title, proc, (l,t,r,b), iconic)]，只含可见且够大的顶层窗口"""
    out = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(h, _):
        try:
            if not user32.IsWindowVisible(h):
                return True
            n = user32.GetWindowTextLengthW(h)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            r = wintypes.RECT()
            user32.GetWindowRect(h, ctypes.byref(r))
            w, hgt = r.right - r.left, r.bottom - r.top
            if w < 400 or hgt < 300:
                return True
            # 只保留无 owner 的主窗口（排除弹出菜单/提示框）
            GA_ROOTOWNER = 3
            if user32.GetAncestor(h, GA_ROOTOWNER) != h:
                return True
            out.append((h, buf.value, _proc_name(pid.value), (r.left, r.top, r.right, r.bottom), bool(user32.IsIconic(h))))
        except Exception:
            pass
        return True

    user32.EnumWindows(proto(_cb), 0)
    return out


def score_window(cfg, title, proc, cmdline=""):
    """按进程、标题、命令行和排除规则给窗口打分；0 表示不匹配。"""
    rules = cfg.get("match") if isinstance(cfg.get("match"), dict) else {}
    title_any = rules.get("title_any", cfg.get("title_kw", []))
    title_all = rules.get("title_all", [])
    title_exclude = rules.get("title_exclude", rules.get("exclude_title_kw", []))
    cmd_any = rules.get("cmd_any", [])
    cmd_all = rules.get("cmd_all", [])
    cmd_exclude = rules.get("cmd_exclude", rules.get("exclude_cmd_kw", []))

    title_l = (title or "").lower()
    cmd_l = (cmdline or "").lower()
    procs = {str(p).lower() for p in cfg.get("procs", []) if str(p).strip()}

    if _longest_hit(title_l, title_exclude) or _longest_hit(cmd_l, cmd_exclude):
        return 0, {}
    if title_all and not _all_hit(title_l, title_all):
        return 0, {}
    if cmd_all and not _all_hit(cmd_l, cmd_all):
        return 0, {}

    proc_match = bool(proc) and proc in procs
    title_hit = _longest_hit(title_l, title_any)
    cmd_hit = _longest_hit(cmd_l, cmd_any)
    require_specific = bool(cfg.get("require_specific", bool(rules)))

    # require_specific 用于 WindowsTerminal/cmd 等通用宿主：
    # 只有标题或命令行能证明里面跑的是目标 CLI，才允许聚焦。
    if require_specific and not (title_hit or cmd_hit):
        return 0, {}
    if not procs and not title_hit and not cmd_hit:
        return 0, {}
    if procs and not proc_match and not title_hit and not cmd_hit:
        return 0, {}

    score = 0
    if proc_match:
        score += 10_000_000
    if title_hit:
        score += 50_000_000 + len(title_hit) * 1_000_000
    if cmd_hit:
        # 命令行通常比窗口标题更能区分 codex/claude/node 子进程。
        score += 70_000_000 + len(cmd_hit) * 1_000_000

    return score, {"proc": proc_match, "title": title_hit, "cmd": cmd_hit}


def find_app_window(app_key):
    cfg = APPS[app_key]
    best = None

    for h, title, proc, rect, iconic in enum_windows():
        ctx_proc, cmdline = _proc_context(_window_pid(h))
        score, reasons = score_window(cfg, title, ctx_proc or proc, cmdline)
        if score <= 0:
            continue

        area = max(1, (rect[2] - rect[0]) * (rect[3] - rect[1]))
        score += area
        if iconic:
            score -= 1_000_000

        if best is None or score > best[0]:
            best = (score, h, title, rect, iconic, reasons)

    if not best:
        return None
    _, h, title, rect, iconic, reasons = best
    return {"hwnd": h, "title": title, "rect": rect, "iconic": iconic, "match": reasons}


def _window_pid(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def force_foreground(hwnd):
    """尽量可靠地把窗口切到前台（含 ALT 键绕过前台锁）"""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)
    try:
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.BringWindowToTop(hwnd)
    except Exception:
        pass
    time.sleep(0.35)
    return user32.GetForegroundWindow() == hwnd


def click_at(x, y):
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.04)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.03)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def send_win_h_dictation():
    """发送 Windows 自带语音听写快捷键 Win+H。

    这是终端、CLI 和未适配 GUI 应用的兜底方案；要求系统默认麦克风为 CABLE Output，
    且目标窗口拥有键盘焦点。管理员窗口可能要求本程序也以管理员权限运行。
    """
    try:
        user32.keybd_event(VK_LWIN, 0, 0, 0)
        time.sleep(0.05)
        user32.keybd_event(VK_H, 0, 0, 0)
        time.sleep(0.05)
        user32.keybd_event(VK_H, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.05)
        user32.keybd_event(VK_LWIN, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception as e:
        log.warning("发送 Win+H 失败：%s", e)
        return False


def _run_powershell_json(command, timeout=25):
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                      "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not os.path.exists(ps):
        ps = "powershell.exe"
    wrapped = "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; " + command
    p = subprocess.run(
        [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", wrapped],
        capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
    )
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or "PowerShell 返回非 0").strip()[:500])
    data = json.loads(p.stdout.strip() or "[]")
    if isinstance(data, dict):
        data = [data]
    return data if isinstance(data, list) else []


def discover_start_apps(force=False):
    """枚举开始菜单/UWP 应用，缓存到用户目录，避免每次唤醒都调用 PowerShell。"""
    if not force:
        try:
            with open(DISCOVERY_CACHE, "r", encoding="utf-8") as f:
                cached = json.load(f)
            if time.time() - cached.get("updated", 0) < 24 * 3600:
                return cached.get("apps", [])
        except Exception:
            pass

    apps = []
    try:
        rows = _run_powershell_json("Get-StartApps | ConvertTo-Json -Compress -Depth 3")
        for row in rows:
            name = str(row.get("Name") or "").strip()
            app_id = str(row.get("AppID") or row.get("AppId") or "").strip()
            if name and app_id:
                apps.append({"name": name, "app_id": app_id})
    except Exception as e:
        log.warning("枚举开始菜单应用失败：%s", e)

    try:
        os.makedirs(os.path.dirname(DISCOVERY_CACHE), exist_ok=True)
        tmp = DISCOVERY_CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"updated": time.time(), "apps": apps}, f, ensure_ascii=False)
        os.replace(tmp, DISCOVERY_CACHE)
    except Exception:
        log.debug("写入应用发现缓存失败", exc_info=True)
    return apps


def find_start_app(names, force_scan=False):
    names = [str(n).lower() for n in (names or []) if str(n).strip()]
    if not names:
        return None
    apps = discover_start_apps(force=force_scan)

    def score(app):
        name = app["name"].lower()
        app_id = app["app_id"].lower()
        best = 0
        for q in names:
            if name == q or app_id == q:
                best = max(best, 1000 + len(q))
            elif name.startswith(q):
                best = max(best, 500 + len(q))
            elif q in name or q in app_id:
                best = max(best, 100 + len(q))
        return best

    ranked = [(score(a), a) for a in apps]
    ranked = [x for x in ranked if x[0] > 0]
    if not ranked:
        return None
    ranked.sort(key=lambda x: x[0], reverse=True)
    return ranked[0][1]


def _resolve_executable(target):
    if not target:
        return None
    if target.startswith("shell:"):
        return target
    if os.path.exists(target):
        return target
    return shutil.which(target)


def resolve_launch_spec(cfg, force_scan=False):
    """返回 (启动目标, 参数列表)。UWP 的 shell: 启动不附带命令行参数。"""
    pairs = [
        (str(cfg.get("launch") or "").strip(), cfg.get("launch_args")),
        (str(cfg.get("fallback_launch") or "").strip(), cfg.get("fallback_launch_args")),
    ]
    for raw_target, raw_args in pairs:
        target = _resolve_executable(raw_target)
        if not target:
            continue
        args = [str(x) for x in (raw_args or [])]
        if target.startswith("shell:"):
            args = []
        return target, args

    app = find_start_app(cfg.get("start_names") or [cfg.get("name", "")], force_scan=force_scan)
    if app:
        return "shell:AppsFolder\\" + app["app_id"], []
    return None, []


def resolve_launch_target(cfg, force_scan=False):
    target, _args = resolve_launch_spec(cfg, force_scan=force_scan)
    return target


def launch_target(target, args=None):
    args = [str(x) for x in (args or [])]
    if target.startswith("shell:"):
        subprocess.Popen(["explorer.exe", target])
    elif args:
        subprocess.Popen([target] + args, close_fds=True)
    elif target.lower().endswith(".lnk") or os.path.exists(target):
        os.startfile(target)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(target, shell=True)


def get_cursor_pos():
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def get_window_rect(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def calibrate_app(app_key, countdown=8):
    """让用户把鼠标移到目标麦克风按钮上，倒计时结束后记录相对坐标。"""
    if app_key not in APPS:
        print(f"未知应用：{app_key}")
        return 2

    cfg = APPS[app_key]
    win = find_app_window(app_key)
    if not win:
        target = resolve_launch_target(cfg, force_scan=True)
        if not target:
            print(f"没有找到或启动 {cfg['name']}，请先手动打开它后再校准。")
            return 3
        launch_target(target)
        deadline = time.time() + 20
        while time.time() < deadline:
            win = find_app_window(app_key)
            if win:
                break
            time.sleep(0.5)
    if not win:
        print(f"已尝试启动 {cfg['name']}，但未找到窗口；请打开窗口后重试。")
        return 4

    force_foreground(win["hwnd"])
    print(f"请在 {countdown} 秒内把鼠标移到【{cfg['name']} 的语音/麦克风按钮】上，不要点击……")
    for i in range(countdown, 0, -1):
        print(i, flush=True)
        time.sleep(1)

    x, y = get_cursor_pos()
    fg = user32.GetForegroundWindow() or win["hwnd"]
    l, t, r, b = get_window_rect(fg)
    w, h = max(1, r - l), max(1, b - t)
    fx, fy = (x - l) / w, (y - t) / h
    if not (0 <= fx <= 1 and 0 <= fy <= 1):
        print(f"鼠标点 ({x},{y}) 不在前台窗口矩形 ({l},{t},{r},{b}) 内，未保存。")
        return 5

    user_cfg = load_user_config()
    apps_cfg = user_cfg.setdefault("apps", {})
    one = apps_cfg.setdefault(app_key, {})
    one["action"] = "mic"
    one["mic"] = ["frac", round(fx, 5), round(fy, 5)]
    one["calibrated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_user_config(user_cfg)

    APPS[app_key] = _deep_merge(APPS[app_key], one)
    print(f"已保存 {cfg['name']} 校准坐标：frac=({fx:.5f}, {fy:.5f})，像素=({x},{y})")
    print("下次说对应唤醒词时会使用该位置。")
    return 0


def _uia_doubao_mic_point(hwnd, right_off=30, bottom_off=24):
    try:
        from pywinauto import Application
        app = Application(backend="uia").connect(handle=hwnd)
        w = app.window(handle=hwnd)
        for c in w.descendants():
            try:
                if c.element_info.automation_id == "input-engine-container":
                    r = c.rectangle()
                    return (r.right - right_off, r.bottom - bottom_off)
            except Exception:
                pass
    except Exception as e:
        log.debug("uia doubao mic failed: %s", e)
    return None


VOICE_STRONG_RE = re.compile(
    r"(语音输入|语音听写|开始语音|语音转文字|按住说话|点击说话|麦克风输入|"
    r"voice\s*input|speech[- ]?to[- ]?text|dictation|start\s*voice)",
    re.I,
)
VOICE_MIC_RE = re.compile(r"(麦克风|话筒|语音|听写|microphone|\bmic\b|voice|speech)", re.I)
VOICE_EXCLUDE_RE = re.compile(
    r"(设置|权限|关闭|取消|删除|测试|音量|扬声器|通话|视频|邀请|搜索|历史|下载|"
    r"settings?|permission|close|cancel|delete|test|volume|speaker|call|video|invite|search|history)",
    re.I,
)


def _uia_generic_mic_point(hwnd, cfg=None):
    """在常见 Electron/原生客户端里按控件名找语音按钮；找不到就返回 None。"""
    cfg = cfg or {}
    try:
        from pywinauto import Application
        app = Application(backend="uia").connect(handle=hwnd)
        win = app.window(handle=hwnd)
        extra_keywords = [str(x).lower() for x in cfg.get("uia_keywords", []) if str(x).strip()]
        best = None

        for c in win.descendants():
            try:
                if not c.is_visible() or not c.is_enabled():
                    continue
                info = c.element_info
                name = str(getattr(info, "name", "") or "").strip()
                auto_id = str(getattr(info, "automation_id", "") or "").strip()
                control_type = str(getattr(info, "control_type", "") or "")
                haystack = f"{name} {auto_id} {control_type}".lower()

                if not haystack.strip() or VOICE_EXCLUDE_RE.search(haystack):
                    continue
                # 豆包 input-engine-container 是整个输入容器，不是可点击的小麦克风。
                if "input-engine-container" in auto_id.lower():
                    continue

                strong = bool(VOICE_STRONG_RE.search(haystack))
                mic = bool(VOICE_MIC_RE.search(haystack))
                extra_hit = any(k in haystack for k in extra_keywords)
                if not (strong or mic or extra_hit):
                    continue

                r = c.rectangle()
                cw, ch = r.right - r.left, r.bottom - r.top
                if cw <= 4 or ch <= 4 or cw > 240 or ch > 240:
                    continue

                score = 0
                if strong:
                    score += 100
                if extra_hit:
                    score += 90
                if re.search(r"(麦克风|话筒|microphone|\bmic\b)", haystack, re.I):
                    score += 60
                if "button" in control_type.lower():
                    score += 20
                if 16 <= cw <= 96 and 16 <= ch <= 96:
                    score += 15
                if name:
                    score += 8
                if "send" in haystack or "发送" in haystack:
                    score -= 80

                if best is None or score > best[0]:
                    best = (score, (r.left + cw // 2, r.top + ch // 2), name or auto_id or control_type)
            except Exception:
                continue

        if best and best[0] >= 70:
            log.info("UIA 找到语音控件：%s，位置=%s，评分=%s", best[2], best[1], best[0])
            return best[1]
    except Exception as e:
        log.debug("通用 UIA 语音控件查找失败：%s", e)
    return None


def resolve_mic_point(app_key, hwnd, rect):
    cfg = APPS[app_key]
    l, t, r, b = rect
    w, h = r - l, b - t
    mic = cfg.get("mic")

    # 1. 已知客户端的专用 UIA 定位规则。
    if mic and mic[0] == "uia":
        p = _uia_doubao_mic_point(hwnd, mic[1], mic[2])
        if p:
            return p

    # 2. 通用 UIA 控件名识别；客户端改版导致比例坐标漂移时优先尝试它。
    if cfg.get("uia_detect", True):
        p = _uia_generic_mic_point(hwnd, cfg)
        if p:
            return p

    # 3. 用户校准或内置比例坐标。
    if mic and mic[0] == "frac":
        return (l + w * mic[1], t + h * mic[2])

    fc = cfg.get("fallback_frac")
    if fc:
        return (l + w * fc[0], t + h * fc[1])

    # 4. 最后兜底：窗口中下部，避免直接点屏幕中心的内容区。
    return (l + w * 0.5, t + h * 0.88)


# ---------------------------------------------------------------- 切换流程
_lock = threading.Lock()
_cooldown = {}  # app_key -> 上次触发时间
_worker = None


def switch_app(app_key, keyword):
    global _worker
    with _lock:
        now = time.time()
        if now - _cooldown.get(app_key, 0) < 2.0:
            return
        _cooldown[app_key] = now
        if _worker and _worker.is_alive():
            log.info("上一个切换还在进行，忽略《%s》", keyword)
            return
        _worker = threading.Thread(target=_do_switch, args=(app_key, keyword), daemon=True)
        _worker.start()


def _do_switch(app_key, keyword):
    cfg = APPS[app_key]
    log.info("[唤醒] 《%s》→ %s，开始切换…", keyword, cfg["name"])
    t0 = time.time()

    win = find_app_window(app_key)
    if not win and app_key != "dictation":
        target, launch_args = resolve_launch_spec(cfg, force_scan=True)
        if not target:
            log.error("%s 未运行，且没有找到可用启动入口；可在 voice_apps.json 配置 launch/start_names", cfg["name"])
            return
        log.info("%s 未运行，正在启动：%s %s", cfg["name"], target, " ".join(launch_args))
        try:
            launch_target(target, launch_args)
        except Exception as e:
            log.error("启动失败：%s", e)
            return
        deadline = time.time() + 25
        while time.time() < deadline and not win:
            time.sleep(0.4)
            win = find_app_window(app_key)
        if not win:
            log.error("%s 启动超时，未找到匹配窗口", cfg["name"])
            return

    if win:
        hwnd, rect = win["hwnd"], win["rect"]
        ok = force_foreground(hwnd)
        time.sleep(cfg.get("focus_delay", 0.45 if ok else 0.8))
        # 前台后再取一次窗口位置（窗口可能被还原/移动）
        win2 = find_app_window(app_key)
        if win2:
            hwnd, rect = win2["hwnd"], win2["rect"]
    else:
        # “当前窗口听写”不抢窗口、不启动应用，只给当前前台窗口发送快捷键。
        hwnd, rect, ok = user32.GetForegroundWindow(), (0, 0, 0, 0), True
        time.sleep(0.15)

    action = cfg.get("action", "mic")
    if action == "dictation":
        hotkey = cfg.get("dictation", "win_h")
        if hotkey == "win_h":
            sent = send_win_h_dictation()
        else:
            log.warning("未知听写快捷键配置：%s", hotkey)
            sent = False
        log.info("[完成] 已聚焦 %s（前台=%s），发送系统听写快捷键，sent=%s，耗时 %.2fs",
                 cfg["name"], ok, sent, time.time() - t0)
        return

    x, y = resolve_mic_point(app_key, hwnd, rect)
    click_at(x, y)
    log.info("[完成] 已切到 %s（前台=%s），点击语音按钮 (%d,%d)，耗时 %.2fs",
             cfg["name"], ok, x, y, time.time() - t0)


# ---------------------------------------------------------------- 唤醒词识别
def find_cable_input_device():
    """找 WASAPI 的 CABLE Output 采集设备（拿不到就退回 MME，再不行用默认输入）"""
    best = None
    for i, d in enumerate(sd.query_devices()):
        nm = d["name"].lower()
        if "cable output" not in nm or d["max_input_channels"] < 1:
            continue
        try:
            ha = sd.query_hostapis(d["hostapi"])["name"].lower()
        except Exception:
            ha = ""
        if "wasapi" in ha:
            return i, d["default_samplerate"], d["max_input_channels"]
        if best is None:
            best = (i, d["default_samplerate"], d["max_input_channels"])
    if best:
        return best
    di = sd.default.device[0]
    d = sd.query_devices(di)
    return di, d["default_samplerate"], d["max_input_channels"]


def load_kws():
    import sherpa_onnx
    if not os.path.isdir(KWS_DIR):
        raise RuntimeError("找不到 KWS 模型目录：" + KWS_DIR)
    def pick(prefix):
        for f in os.listdir(KWS_DIR):
            if f.startswith(prefix) and f.endswith(".int8.onnx"):
                return os.path.join(KWS_DIR, f)
        raise RuntimeError("模型缺少文件：" + prefix)
    kw = KW_FILE if os.path.isfile(KW_FILE) else os.path.join(KWS_DIR, "keywords.txt")
    kws = sherpa_onnx.KeywordSpotter(
        tokens=os.path.join(KWS_DIR, "tokens.txt"),
        encoder=pick("encoder-epoch-12"),
        decoder=pick("decoder-epoch-12"),
        joiner=pick("joiner-epoch-12"),
        keywords_file=kw,
        num_threads=2,
        sample_rate=16000,
        feature_dim=80,
        keywords_score=1.5,
        keywords_threshold=0.25,
        max_active_paths=4,
    )
    log.info("关键词模型已加载：%s", kw)
    return kws


def main():
    hide_console_window()
    log.info("==== Malink 语音调度器启动 ====")
    kws = load_kws()

    dev_idx, sr, ch = find_cable_input_device()
    log.info("监听设备 #%d %s 采样率=%s 通道=%d", dev_idx, sd.query_devices(dev_idx)["name"], sr, ch)
    ch = min(ch, 2)
    sr = int(sr)
    block = int(sr * 0.1)  # 0.1 秒一块
    stream = sd.InputStream(device=dev_idx, samplerate=sr, channels=ch, dtype="float32", blocksize=block, latency="low")

    stream.start()
    log.info("开始监听唤醒词…")
    kws_stream = kws.create_stream()
    last_seen = {}
    try:
        while True:
            data, _overflow = stream.read(block)
            if data.ndim > 1:
                mono = data.mean(axis=1)
            else:
                mono = data
            if sr != 16000:
                # 简单抗混叠 + 抽取到 16k
                n = int(round(len(mono) * 16000 / sr))
                mono16 = np.interp(np.linspace(0, len(mono) - 1, n), np.arange(len(mono)), mono).astype(np.float32)
            else:
                mono16 = mono.astype(np.float32)
            kws_stream.accept_waveform(16000, mono16)
            while kws.is_ready(kws_stream):
                kws.decode_stream(kws_stream)
                r = kws.get_result(kws_stream)
                if r:
                    label = r.strip().lstrip("@")
                    kws.reset_stream(kws_stream)
                    log.info("命中唤醒词：%s", label)
                    app_key = KEYMAP.get(label) or KEYMAP.get(label.lower())
                    if app_key:
                        switch_app(app_key, label)
                    else:
                        log.info("未配置该唤醒词对应的应用：%s", label)
    finally:
        stream.stop()
        stream.close()


def doctor(force_scan=False):
    """只读检查模型、虚拟麦克风、开始菜单发现和应用窗口匹配情况。"""
    problems = []

    is_admin = False
    try:
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        pass

    print("MALIVE 语音调度器自检")
    print("-" * 72)
    print(f"Python：{sys.version.split()[0]}")
    print(f"系统：{sys.getwindowsversion().major}.{sys.getwindowsversion().minor}")
    print(f"管理员权限：{'是' if is_admin else '否（普通权限无法向管理员窗口注入按键）'}")
    print(f"源码目录：{BASE}")

    print("\n[1] 唤醒词模型")
    print(f"模型目录：{KWS_DIR}")
    if os.path.isdir(KWS_DIR):
        print("模型目录存在")
        for name in ("tokens.txt",):
            path = os.path.join(KWS_DIR, name)
            if not os.path.isfile(path):
                problems.append(f"缺少 {name}")
        for prefix in ("encoder-epoch-12", "decoder-epoch-12", "joiner-epoch-12"):
            if not any(f.startswith(prefix) and f.endswith(".int8.onnx") for f in os.listdir(KWS_DIR)):
                problems.append(f"缺少 {prefix}*.int8.onnx")
    else:
        problems.append("KWS 模型目录不存在")

    if os.path.isfile(KW_FILE):
        with open(KW_FILE, "r", encoding="utf-8") as f:
            kw_count = sum(1 for line in f if line.strip())
        print(f"唤醒词文件：{KW_FILE}（{kw_count} 行）")
    else:
        problems.append(f"缺少唤醒词文件：{KW_FILE}")

    print("\n[2] 音频输入")
    try:
        default_in = sd.default.device[0]
        if default_in is not None and default_in >= 0:
            di = sd.query_devices(default_in)
            print(f"系统默认输入：#{default_in} {di['name']}")
        cable = []
        for i, d in enumerate(sd.query_devices()):
            if "cable output" in d["name"].lower() and d["max_input_channels"] > 0:
                cable.append((i, d["name"], d["default_samplerate"]))
        if cable:
            for i, name, sr in cable:
                print(f"检测到虚拟麦克风：#{i} {name} ({int(sr)} Hz)")
        else:
            problems.append("未检测到 CABLE Output；将尝试使用系统默认麦克风")
    except Exception as e:
        problems.append(f"音频设备枚举失败：{e}")

    print("\n[3] 应用发现")
    try:
        apps = discover_start_apps(force=force_scan)
        cache_age = ""
        if os.path.isfile(DISCOVERY_CACHE):
            age_h = (time.time() - os.path.getmtime(DISCOVERY_CACHE)) / 3600
            cache_age = f"，缓存更新于 {age_h:.1f} 小时前"
        print(f"开始菜单/UWP 条目：{len(apps)}{cache_age}")
    except Exception as e:
        problems.append(f"应用发现失败：{e}")

    print("\n[4] 当前窗口匹配")
    for key, cfg in APPS.items():
        if key == "dictation":
            print(f"- {key:<15} 通用听写，作用于当前前台窗口")
            continue
        win = find_app_window(key)
        if win:
            why = win.get("match") or {}
            reason = why.get("cmd") or why.get("title") or ("进程" if why.get("proc") else "")
            print(f"- {key:<15} 运行中：{win['title'][:42]}（匹配：{reason}）")
        else:
            target = resolve_launch_target(cfg, force_scan=False)
            print(f"- {key:<15} 未匹配窗口；启动入口：{target or '未发现，可用 --discover 重建缓存'}")

    print("\n[5] 终端听写注意事项")
    print("Win+H 依赖 Windows 听写功能、听写语言和当前输入焦点；管理员终端需以相同或更高权限运行本程序。")

    print("\n结果：")
    if problems:
        for p in problems:
            print(f"  ! {p}")
        return 1
    print("  未发现静态配置问题。真实点击和听写落字仍需真人语音验收。")
    return 0


def print_apps(force_scan=False):
    print(f"{'KEY':<16}{'动作':<10}{'状态':<10}名称 / 窗口")
    print("-" * 88)
    for key, cfg in APPS.items():
        win = None if key == "dictation" else find_app_window(key)
        if win:
            state = "运行中"
            detail = win["title"][:48]
        elif key == "dictation":
            state = "通用"
            detail = "作用于当前前台窗口"
        else:
            target = resolve_launch_target(cfg, force_scan=force_scan)
            state = "可启动" if target else "未发现"
            detail = cfg.get("name", "")
            if target and force_scan:
                detail += f" -> {target}"
        print(f"{key:<16}{cfg.get('action', 'mic'):<10}{state:<10}{detail}")


def cli(argv=None):
    parser = argparse.ArgumentParser(description="MALIVE Windows 语音唤醒与应用切换器")
    parser.add_argument("--list", action="store_true", help="列出已配置应用和当前窗口状态")
    parser.add_argument("--doctor", action="store_true", help="只读检查模型、音频、应用发现和窗口匹配")
    parser.add_argument("--discover", action="store_true", help="强制重新扫描开始菜单并解析启动入口")
    parser.add_argument("--test", metavar="APP_KEY", help="立即执行一次切换/听写动作")
    parser.add_argument("--calibrate", metavar="APP_KEY", help="倒计时采集目标麦克风按钮坐标")
    parser.add_argument("--seconds", type=int, default=8, help="校准倒计时秒数，默认 8")
    args = parser.parse_args(argv)

    if args.doctor:
        return doctor(force_scan=args.discover)
    if args.list or args.discover:
        print_apps(force_scan=args.discover)
        return 0
    if args.calibrate:
        return calibrate_app(args.calibrate, countdown=max(3, args.seconds))
    if args.test:
        if args.test not in APPS:
            print(f"未知应用：{args.test}；可用：{', '.join(APPS)}")
            return 2
        _do_switch(args.test, "CLI测试")
        time.sleep(1.0)
        return 0

    main()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(cli())
    except Exception as exc:  # 让日志留下崩溃原因
        log.exception("语音调度器异常退出：%s", exc)
        raise