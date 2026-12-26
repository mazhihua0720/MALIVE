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
import ctypes
import logging
import os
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

log = logging.getLogger("voice_router")
log.setLevel(logging.INFO)
_h = RotatingFileHandler(LOG_PATH, maxBytes=1024 * 512, backupCount=2, encoding="utf-8")
_h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
log.addHandler(_h)
_sh = logging.StreamHandler(sys.stdout)
_sh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
log.addHandler(_sh)

# ---------------------------------------------------------------- 应用配置
# mic: ("frac", x, y) 相对窗口矩形比例；("uia", 右缩进, 底缩进) 依据豆包输入容器定位
APPS = {
    "doubao": {
        "name": "豆包",
        "procs": {"doubao.exe"},
        "title_kw": ("豆包", ""),
        "launch": r"shell:AppsFolder\Doubao.ChatApp",
        "mic": ("uia", 30, 24),
        "fallback_frac": (0.4716, 0.9485),
    },
    "qianwen": {
        "name": "千问",
        "procs": {"qianwen.exe"},
        "title_kw": ("千问", "Qianwen", "通义"),
        "launch": r"shell:AppsFolder\Qianwen",
        "mic": ("frac", 0.7266, 0.5329),
    },
    "workbuddy": {
        "name": "WorkBuddy",
        "procs": {"workbuddy-app.exe", "workbuddy.exe"},
        "title_kw": ("WorkBuddy",),
        "launch": r"shell:AppsFolder\WorkBuddy.WorkBuddy",
        "mic": ("frac", 0.8963, 0.4944),
    },
}

# 唤醒词标签 → 应用 key
KEYMAP = {
    "豆包": "doubao",
    "千问": "qianwen",
    "通义": "qianwen",
    "workbuddy": "workbuddy",
    "伙伴": "workbuddy",
}

SW_RESTORE = 9
SW_SHOW = 5
VK_MENU = 0x12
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


def find_app_window(app_key):
    cfg = APPS[app_key]
    best = None
    for h, title, proc, rect, iconic in enum_windows():
        if proc not in cfg["procs"]:
            continue
        area = max(1, (rect[2] - rect[0]) * (rect[3] - rect[1]))
        if best is None or area > best[0]:
            best = (area, h, title, rect, iconic)
    if not best:
        return None
    _, h, title, rect, iconic = best
    return {"hwnd": h, "title": title, "rect": rect, "iconic": iconic}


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


def resolve_mic_point(app_key, hwnd, rect):
    cfg = APPS[app_key]
    l, t, r, b = rect
    w, h = r - l, b - t
    mic = cfg.get("mic")
    if mic:
        if mic[0] == "uia":
            p = _uia_doubao_mic_point(hwnd, mic[1], mic[2])
            if p:
                return p
            fc = cfg.get("fallback_frac")
            if fc:
                return (l + w * fc[0], t + h * fc[1])
        elif mic[0] == "frac":
            return (l + w * mic[1], t + h * mic[2])
    return (l + w * 0.5, t + h * 0.5)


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
    if not win:
        log.info("%s 未运行，正在启动：%s", cfg["name"], cfg["launch"])
        try:
            subprocess.Popen(["explorer.exe", cfg["launch"]])
        except Exception as e:
            log.error("启动失败：%s", e)
            return
        deadline = time.time() + 20
        while time.time() < deadline and not win:
            time.sleep(0.4)
            win = find_app_window(app_key)
        if not win:
            log.error("%s 启动超时，未找到窗口", cfg["name"])
            return

    hwnd, rect = win["hwnd"], win["rect"]
    ok = force_foreground(hwnd)
    time.sleep(0.45 if ok else 0.8)
    # 前台后再取一次窗口位置（窗口可能被还原/移动）
    win2 = find_app_window(app_key)
    if win2:
        hwnd, rect = win2["hwnd"], win2["rect"]
    x, y = resolve_mic_point(app_key, hwnd, rect)
    click_at(x, y)
    log.info("[完成] 已切到 %s（前台=%s），点击语音按钮 (%d,%d)，耗时 %.2fs", cfg["name"], ok, x, y, time.time() - t0)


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
                    label = r.strip()
                    kws.reset_stream(kws_stream)
                    log.info("命中唤醒词：%s", label)
                    app_key = KEYMAP.get(label.lower()) if label.lower() in KEYMAP else KEYMAP.get(label)
                    if app_key:
                        switch_app(app_key, label)
                    else:
                        log.info("未配置该唤醒词对应的应用：%s", label)
    finally:
        stream.stop()
        stream.close()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # 让日志留下崩溃原因
        log.exception("语音调度器异常退出：%s", exc)
        raise