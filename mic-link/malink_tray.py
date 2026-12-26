# -*- coding: utf-8 -*-
"""Malink 电脑端托盘客户端（PySide6）。

右下角系统托盘出现金色麦克风图标：左键点一下 → 弹出本机二维码窗口，
手机点 ＋ 扫一下即可自动添加并切换（名称随码带入）。
右键菜单：显示二维码 / 打开手机页面 / 退出。
若本机服务（server.py，8443 端口）还没起来，客户端会自动把它拉起来。
"""
import io
import json
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from pathlib import Path

QT_OK = True
QT_ERR = ""
try:
    from PySide6.QtCore import QObject, QPoint, QRect, Qt, QTimer, Signal
    from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPen, QPixmap
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                                   QMenu, QPushButton, QSystemTrayIcon, QVBoxLayout,
                                   QWidget)
except Exception as _e:          # Win7 / 8.1 / Server2012 等无 Qt6：降级 pystray
    QT_OK = False
    QT_ERR = str(_e)

try:
    import wincompat
except Exception:
    wincompat = None


def sys_log(msg):
    try:
        with open(BASE / "tray.log", "a", encoding="utf-8") as fp:
            fp.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass

FROZEN = bool(getattr(sys, "frozen", False))
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PORT = 8443
ICON_PATH = BASE / "malink.ico"
SINGLETON_NAME = "MalinkTrayClient_v1"
SSL_CTX = ssl._create_unverified_context()

BG = "#0a0d13"
CARD = "#12151d"
INK = "#e9e4d8"
MUTED = "#8a8f9c"
GOLD = "#d3b078"
GOLD2 = "#f0d9a8"


# ---------------------------------------------------------------- 与本机服务通信
def api_get(path, timeout=1.2):
    req = urllib.request.Request("https://127.0.0.1:%d%s" % (PORT, path),
                                 headers={"Cache-Control": "no-store"})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        return r.read()


def server_alive():
    try:
        api_get("/api/version", 0.8)
        return True
    except Exception:
        return False


def ensure_server(wait=15):
    if server_alive():
        return True
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        if FROZEN:   # 打包后的 exe：自己以 --server 模式再起一个服务进程
            cmd = [sys.executable, "--server"]
        else:
            cmd = [sys.executable, str(BASE / "server.py")]
        subprocess.Popen(cmd, cwd=str(BASE), close_fds=True, creationflags=flags)
    except Exception:
        pass
    t0 = time.time()
    while time.time() - t0 < wait:
        if server_alive():
            return True
        time.sleep(0.5)
    return False


def self_info():
    """从服务端拿到本机名称 / IP / 端口；拿不到就退回本地文件与网卡探测。"""
    try:
        d = json.loads(api_get("/api/pcs", 1.5).decode("utf-8"))
        for p in d.get("pcs", []):
            if p.get("self"):
                return p
    except Exception:
        pass
    ip = "127.0.0.1"
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    name = socket.gethostname()
    try:
        p = BASE / "name.txt"
        if p.exists() and p.read_text(encoding="utf-8").strip():
            name = p.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return {"name": name, "ip": ip, "port": PORT}


def qr_bytes():
    return api_get("/qr.png", 2.5)


# ---------------------------------------------------------------- 图标
def fallback_pixmap(size=64):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setBrush(QColor("#12151d"))
    p.setPen(QPen(QColor(GOLD), 2))
    p.drawRoundedRect(2, 2, size - 4, size - 4, 14, 14)
    p.setPen(QPen(QColor(GOLD2), 3, Qt.SolidLine, Qt.RoundCap))
    p.setBrush(QColor(GOLD2))
    r = size / 64.0
    p.drawRoundedRect(int(26 * r), int(12 * r), int(12 * r), int(22 * r), 6 * r, 6 * r)
    p.setBrush(Qt.NoBrush)
    p.drawArc(int(18 * r), int(20 * r), int(28 * r), int(22 * r), 0, 180 * 16)
    p.drawLine(int(32 * r), int(42 * r), int(32 * r), int(50 * r))
    p.drawLine(int(24 * r), int(51 * r), int(40 * r), int(51 * r))
    p.end()
    return pm


def tray_icon():
    if ICON_PATH.exists():
        ic = QIcon(str(ICON_PATH))
        if not ic.isNull():
            return ic
    return QIcon(fallback_pixmap(64))


# ---------------------------------------------------------------- 二维码窗口
class QrWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Malink 客户端")
        self.setFixedSize(380, 596)
        self.setWindowIcon(tray_icon())
        self.setStyleSheet("""
            QWidget#root { background: %s; }
            QLabel { color: %s; }
            QLabel#overline { color: %s; font-size: 9px; letter-spacing: 3px; }
            QLabel#name { color: %s; font-size: 19px; font-weight: 700; }
            QLabel#sub { color: %s; font-size: 10px; }
            QLabel#qrbox { background: #ffffff; padding: 12px; border: 1px solid #232836; }
            QLabel#tip { color: %s; font-size: 13px; font-weight: 700; }
            QLabel#url { color: %s; font-size: 12px; }
            QLabel#foot { color: #4b5162; font-size: 9px; }
            QPushButton { background: %s; color: %s; border: 1px solid #232836; border-radius: 10px;
                          padding: 9px 18px; font-size: 12px; }
            QPushButton:hover { background: #1c2230; color: %s; }
        """ % (BG, INK, MUTED, GOLD2, MUTED, GOLD, INK, CARD, GOLD2, GOLD2))
        self.info = {"name": "Malink", "ip": "127.0.0.1", "port": PORT}
        self.photo = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        root = QWidget(self)
        root.setObjectName("root")
        outer.addWidget(root)
        lay = QVBoxLayout(root)
        lay.setContentsMargins(28, 22, 28, 20)
        lay.setSpacing(6)

        ov = QLabel("M I C L I N K   ·   P C")
        ov.setObjectName("overline")
        ov.setAlignment(Qt.AlignCenter)
        lay.addWidget(ov)

        self.lb_name = QLabel("")
        self.lb_name.setObjectName("name")
        self.lb_name.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lb_name)

        sb = QLabel("本机二维码")
        sb.setObjectName("sub")
        sb.setAlignment(Qt.AlignCenter)
        lay.addWidget(sb)
        lay.addSpacing(10)

        row = QHBoxLayout()
        row.addStretch(1)
        self.lb_qr = QLabel("正在生成二维码…")
        self.lb_qr.setObjectName("qrbox")
        self.lb_qr.setFixedSize(292, 292)
        self.lb_qr.setAlignment(Qt.AlignCenter)
        row.addWidget(self.lb_qr)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addSpacing(12)

        tip = QLabel("手机点 ＋ 扫此码")
        tip.setObjectName("tip")
        tip.setAlignment(Qt.AlignCenter)
        lay.addWidget(tip)
        sub2 = QLabel("扫完自动添加并切换 · 名称随码带入")
        sub2.setObjectName("sub")
        sub2.setAlignment(Qt.AlignCenter)
        lay.addWidget(sub2)
        lay.addSpacing(8)

        self.lb_url = QLabel("")
        self.lb_url.setObjectName("url")
        self.lb_url.setAlignment(Qt.AlignCenter)
        self.lb_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lb_url)
        lay.addSpacing(6)

        btns = QHBoxLayout()
        btns.addStretch(1)
        b1 = QPushButton("打开手机页面")
        b1.setCursor(Qt.PointingHandCursor)
        b1.clicked.connect(self.open_page)
        btns.addWidget(b1)
        b2 = QPushButton("收起")
        b2.setCursor(Qt.PointingHandCursor)
        b2.clicked.connect(self.hide)
        btns.addWidget(b2)
        btns.addStretch(1)
        lay.addLayout(btns)
        lay.addStretch(1)

        foot = QLabel("右键右下角托盘图标可退出客户端")
        foot.setObjectName("foot")
        foot.setAlignment(Qt.AlignCenter)
        lay.addWidget(foot)

    def refresh(self):
        info = self_info()
        self.info = info
        self.lb_name.setText(info["name"])
        self.lb_url.setText("https://%s:%s" % (info["ip"], info["port"]))
        self.setWindowTitle("Malink 客户端 · " + info["name"])
        try:
            data = qr_bytes()
            pm = QPixmap()
            pm.loadFromData(data, "PNG")
            self.photo = pm.scaled(264, 264, Qt.KeepAspectRatio, Qt.FastTransformation)
            self.lb_qr.setPixmap(self.photo)
        except Exception as e:
            self.lb_qr.setText("二维码获取失败\n%s" % e)

    def open_page(self):
        webbrowser.open("https://%s:%s/" % (self.info["ip"], self.info["port"]))

    def show_near_tray(self):
        self.refresh()
        screen = QApplication.primaryScreen()
        geo = screen.availableGeometry() if screen else QRect(0, 0, 1920, 1080)
        # 先置顶再取消置顶，保证从托盘点开时一定弹在最前面
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.show()
        # 按含标题栏的外框尺寸贴齐右下角（任务栏上方）
        fg = self.frameGeometry()
        dx = max(0, fg.width() - self.width())
        dy = max(0, fg.height() - self.height())
        x = geo.right() + 1 - self.width() - dx - 18
        y = geo.bottom() + 1 - self.height() - dy - 10
        self.move(QPoint(max(geo.left() + 8, x), max(geo.top() + 8, y)))
        self.raise_()
        self.activateWindow()
        QTimer.singleShot(900, self._drop_top)

    def _drop_top(self):
        if not self.isVisible():
            return
        self.setWindowFlag(Qt.WindowStaysOnTopHint, False)
        self.show()
        self.raise_()

    def closeEvent(self, ev):
        ev.ignore()
        self.hide()


# ---------------------------------------------------------------- 主程序
class Bridge(QObject):
    wake = Signal()     # 任意线程 → 主线程：弹出二维码窗口
    booted = Signal()   # 任意线程 → 主线程：服务已就绪，刷新信息


def main():
    show_at_start = "--show" in sys.argv
    app = QApplication(sys.argv)
    app.setApplicationName("Malink")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(tray_icon())

    # 单实例：第二次启动（如再次双击快捷方式）通知已运行实例弹出二维码后退出
    probe = QLocalSocket()
    probe.connectToServer(SINGLETON_NAME)
    if probe.waitForConnected(300):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(300)
        probe.disconnectFromServer()
        return
    srv = QLocalServer()
    QLocalServer.removeServer(SINGLETON_NAME)
    srv.listen(SINGLETON_NAME)

    win = QrWindow()
    bridge = Bridge()
    state = {"ready": False}

    def show_now():
        win.show_near_tray()

    def wake_or_boot():
        if state["ready"]:
            bridge.wake.emit()
            return
        # 服务还没起来：后台拉起，好了立刻弹窗
        def worker():
            ensure_server()
            state["ready"] = True
            bridge.wake.emit()
        threading.Thread(target=worker, daemon=True).start()

    def on_new_conn():
        c = srv.nextPendingConnection()
        if c is not None:
            c.waitForReadyRead(200)
            c.disconnectFromServer()
        bridge.wake.emit()

    bridge.wake.connect(show_now, Qt.QueuedConnection)
    srv.newConnection.connect(on_new_conn)

    # 托盘图标与右键菜单
    tray = QSystemTrayIcon(tray_icon(), app)
    tray.setToolTip("Malink 客户端")
    menu = QMenu()
    act_show = QAction("显示二维码", menu)
    act_show.triggered.connect(wake_or_boot)
    act_page = QAction("打开手机页面", menu)
    act_page.triggered.connect(lambda: win.open_page())
    act_quit = QAction("退出", menu)
    act_quit.triggered.connect(app.quit)
    menu.addAction(act_show)
    menu.addAction(act_page)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)

    def on_tray_activated(reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            wake_or_boot()

    tray.activated.connect(on_tray_activated)
    tray.show()

    def on_booted():
        state["ready"] = True
        win.refresh()
        tray.setToolTip("Malink 客户端 · %s（左键点开显示二维码）" % win.info["name"])
        if show_at_start:
            win.show_near_tray()
        else:
            tray.showMessage("Malink 客户端已常驻右下角",
                             "左键点托盘图标 → 弹出本机二维码，手机点 ＋ 扫一下即可添加",
                             QSystemTrayIcon.Information, 3500)

    bridge.booted.connect(on_booted, Qt.QueuedConnection)

    def boot_worker():
        ensure_server()
        bridge.booted.emit()

    threading.Thread(target=boot_worker, daemon=True).start()
    app.exec()


def run_pystray():
    """Win7 SP1 / 8 / 8.1 / Server2008R2~2012R2 等无 Qt6 环境的降级托盘（pystray + Pillow）：
    左键/双击托盘图标或菜单「显示本机二维码」→ 用默认浏览器打开本机二维码页 /qr"""
    import pystray
    from PIL import Image
    ensure_server()
    ic = Image.open(str(ICON_PATH)) if ICON_PATH.exists() else Image.new("RGB", (64, 64), (18, 21, 29))
    url = "https://127.0.0.1:%d" % PORT

    def on_qr(icon, item):
        webbrowser.open(url + "/qr")

    def on_page(icon, item):
        webbrowser.open(url + "/")

    def on_quit(icon, item):
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("显示本机二维码", on_qr, default=True),
        pystray.MenuItem("打开手机页面", on_page),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", on_quit),
    )
    icon = pystray.Icon("Malink", ic, "Malink 客户端（右键菜单 / 左键出码）", menu)
    sys_log("启动 pystray 降级托盘; " + (wincompat.log_line() if wincompat else "no wincompat"))
    icon.run()


def run():
    if "--server" in sys.argv:       # 打包 exe 的服务模式：只跑服务，不起托盘
        import server
        server.run()
        return
    if wincompat:
        sys_log(wincompat.log_line())
    if QT_OK:
        main()
    else:
        sys_log("PySide6 不可用，降级 pystray: " + QT_ERR)
        run_pystray()


if __name__ == "__main__":
    run()