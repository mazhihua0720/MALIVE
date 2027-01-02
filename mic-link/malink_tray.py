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
    from PySide6.QtCore import QObject, QPoint, QRect, Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPen, QPixmap
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                                   QMenu, QMessageBox, QProgressBar, QPushButton,
                                   QSystemTrayIcon, QVBoxLayout, QWidget)
except Exception as _e:          # Win7 / 8.1 / Server2012 等无 Qt6：降级 pystray
    QT_OK = False
    QT_ERR = str(_e)

try:
    import wincompat
except Exception:
    wincompat = None


def hide_console_window():
    """隐藏本进程附带的控制台黑窗（即使被用 python.exe 启动），不退出进程、不影响托盘与后台服务。"""
    if sys.platform != "win32" or "--console" in sys.argv:
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)   # SW_HIDE
    except Exception:
        pass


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
GREEN = "#43e083"
GREEN2 = "#8ff0b8"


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


def request_service_restart(source="pc-tray"):
    """通知看门狗精确重启 server.py；看门狗会在数秒内消费该请求文件。"""
    tools_dir = Path.home() / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    request_file = tools_dir / "malive_restart_request.json"
    payload = {
        "id": str(time.time_ns()),
        "requested_at": time.time(),
        "source": source,
        "port": PORT,
    }
    tmp_file = request_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp_file.replace(request_file)
    return payload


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
    for probe in ("172.16.0.1", "10.8.0.1", "8.8.8.8"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((probe, 80))
            candidate = s.getsockname()[0]
            s.close()
            if candidate and not candidate.startswith(("127.", "169.254.")):
                ip = candidate
                break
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
def tray_pixmap(connected=False, talking=False, pulse=False, connecting=False, size=64):
    """托盘状态图标：灰=未连接，金=等待/连接中，绿=已连接，绿色呼吸=正在传音。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    r = size / 64.0

    if talking and pulse:
        glow = QColor(GREEN)
        glow.setAlpha(78)
        p.setBrush(glow)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(0, 0, size, size, int(18 * r), int(18 * r))
    elif connecting and pulse:
        glow = QColor(GOLD)
        glow.setAlpha(48)
        p.setBrush(glow)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(0, 0, size, size, int(18 * r), int(18 * r))

    if talking or connected:
        main = GREEN
        mic = GREEN2
        dot = GREEN
    elif connecting:
        main = GOLD
        mic = GOLD2
        dot = GOLD2
    else:
        main = "#3a4150"
        mic = "#7d8595"
        dot = "#6b7280"

    border = QColor(main)
    p.setBrush(QColor("#12151d"))
    p.setPen(QPen(border, max(1, int(2 * r))))
    p.drawRoundedRect(int(3 * r), int(3 * r), int(58 * r), int(58 * r), int(14 * r), int(14 * r))

    mic_color = QColor(mic)
    p.setPen(QPen(mic_color, max(2, int(3 * r)), Qt.SolidLine, Qt.RoundCap))
    p.setBrush(mic_color)
    p.drawRoundedRect(int(26 * r), int(12 * r), int(12 * r), int(22 * r), int(6 * r), int(6 * r))
    p.setBrush(Qt.NoBrush)
    p.drawArc(int(18 * r), int(20 * r), int(28 * r), int(22 * r), 0, 180 * 16)
    p.drawLine(int(32 * r), int(42 * r), int(32 * r), int(50 * r))
    p.drawLine(int(24 * r), int(51 * r), int(40 * r), int(51 * r))

    p.setPen(QPen(QColor("#0a0d13"), max(2, int(2.5 * r))))
    p.setBrush(QColor(dot))
    d = int(13 * r)
    p.drawEllipse(int((64 - 17) * r), int((64 - 17) * r), d, d)
    p.end()
    return pm


def tray_icon(connected=False, talking=False, pulse=False, connecting=False):
    return QIcon(tray_pixmap(connected, talking, pulse, connecting))


class QrFetchWorker(QObject):
    ok = Signal(dict, bytes)
    failed = Signal(str)

    def run(self):
        try:
            info = self_info()
            data = qr_bytes()
            self.ok.emit(info, data)
        except Exception as e:
            self.failed.emit(str(e))


# ---------------------------------------------------------------- 二维码窗口
class QrWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Malink 客户端")
        self.setFixedSize(380, 646)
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
        self.connected = False
        self.closing = False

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

        self.qr_overlay = QFrame(self.lb_qr)
        self.qr_overlay.setGeometry(0, 0, 292, 292)
        self.qr_overlay.setStyleSheet(
            "QFrame { background: rgba(255,255,255,242); border: 1px solid #d8dde8;"
            "border-radius: 8px; }"
            "QLabel { color: #172033; font-size: 13px; font-weight: 700; }"
            "QProgressBar { border: none; background: #e8edf5; border-radius: 5px;"
            "height: 8px; text-align: center; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            "stop:0 #d3b078, stop:1 #f0d9a8); border-radius: 5px; }")
        ov = QVBoxLayout(self.qr_overlay)
        ov.setContentsMargins(28, 0, 28, 0)
        ov.addStretch(1)
        self.lb_loading = QLabel("正在刷新二维码…")
        self.lb_loading.setAlignment(Qt.AlignCenter)
        ov.addWidget(self.lb_loading)
        self.qr_progress = QProgressBar()
        self.qr_progress.setRange(0, 0)
        self.qr_progress.setTextVisible(False)
        self.qr_progress.setFixedHeight(8)
        ov.addSpacing(12)
        ov.addWidget(self.qr_progress)
        ov.addStretch(1)
        self.qr_overlay.hide()
        lay.addSpacing(12)

        self.lb_tip = QLabel("等待手机扫码连接…")
        self.lb_tip.setObjectName("tip")
        self.lb_tip.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lb_tip)
        self.lb_sub = QLabel("扫完并连接成功后，本窗口会自动关闭")
        self.lb_sub.setObjectName("sub")
        self.lb_sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lb_sub)
        lay.addSpacing(8)

        self.lb_url = QLabel("")
        self.lb_url.setObjectName("url")
        self.lb_url.setAlignment(Qt.AlignCenter)
        self.lb_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.lb_url)
        lay.addSpacing(6)

        btns = QHBoxLayout()
        b1 = QPushButton("打开手机页面")
        b1.setCursor(Qt.PointingHandCursor)
        b1.clicked.connect(self.open_page)
        btns.addWidget(b1)
        b2 = QPushButton("收起")
        b2.setCursor(Qt.PointingHandCursor)
        b2.clicked.connect(self.hide)
        btns.addWidget(b2)
        lay.addLayout(btns)

        recovery_btns = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新二维码/状态")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.manual_refresh)
        recovery_btns.addWidget(self.btn_refresh)
        self.btn_restart = QPushButton("重启电脑服务")
        self.btn_restart.setCursor(Qt.PointingHandCursor)
        self.btn_restart.clicked.connect(self.confirm_restart_service)
        recovery_btns.addWidget(self.btn_restart)
        lay.addLayout(recovery_btns)
        lay.addStretch(1)

        foot = QLabel("右键右下角托盘图标可退出客户端")
        foot.setObjectName("foot")
        foot.setAlignment(Qt.AlignCenter)
        lay.addWidget(foot)

    def apply_qr(self, info, data):
        self.info = info
        self.lb_name.setText(info["name"])
        self.lb_url.setText("https://%s:%s" % (info["ip"], info["port"]))
        self.setWindowTitle("Malink 客户端 · " + info["name"])
        pm = QPixmap()
        pm.loadFromData(data, "PNG")
        self.photo = pm.scaled(264, 264, Qt.KeepAspectRatio, Qt.FastTransformation)
        self.lb_qr.setPixmap(self.photo)

    def refresh(self):
        try:
            self.apply_qr(self_info(), qr_bytes())
        except Exception as e:
            self.lb_qr.setText("二维码获取失败\n%s" % e)

    def set_loading(self, loading, text="正在刷新二维码…"):
        self.qr_overlay.setVisible(loading)
        self.lb_loading.setText(text)
        self.btn_refresh.setEnabled(not loading)
        if loading:
            self.lb_tip.setText("正在刷新二维码和连接状态…")
            self.lb_sub.setText("请稍候，刷新完成后可重新扫码")

    def manual_refresh(self):
        if getattr(self, "fetch_thread", None) is not None and self.fetch_thread.isRunning():
            return
        self.set_loading(True)
        self.fetch_thread = QThread(self)
        self.fetch_worker = QrFetchWorker()
        self.fetch_worker.moveToThread(self.fetch_thread)
        self.fetch_worker.ok.connect(self._on_qr_ok)
        self.fetch_worker.failed.connect(self._on_qr_failed)
        self.fetch_thread.started.connect(self.fetch_worker.run)
        self.fetch_worker.ok.connect(self.fetch_thread.quit)
        self.fetch_worker.failed.connect(self.fetch_thread.quit)
        self.fetch_thread.finished.connect(self.fetch_worker.deleteLater)
        self.fetch_thread.finished.connect(self.fetch_thread.deleteLater)
        self.fetch_thread.finished.connect(self._on_fetch_finished)
        self.fetch_thread.start()

    def _on_qr_ok(self, info, data):
        try:
            self.apply_qr(info, data)
            self.lb_tip.setText("二维码已刷新")
            self.lb_sub.setText("请用手机 MALIVE 重新扫码；连接成功后窗口会自动关闭")
        except Exception as e:
            self._on_qr_failed(str(e))

    def _on_qr_failed(self, err):
        self.lb_tip.setText("刷新失败")
        self.lb_sub.setText(str(err)[:120])
        self.lb_qr.setText("二维码获取失败\n%s" % str(err)[:80])

    def _on_fetch_finished(self):
        self.set_loading(False)
        self.fetch_thread = None
        self.fetch_worker = None

    def confirm_restart_service(self):
        answer = QMessageBox.question(
            self,
            "重启电脑服务",
            "会断开当前手机连接，并由看门狗在约 10～30 秒内自动恢复。\n\n确定现在重启吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            request_service_restart("pc-qr-window")
            self.lb_tip.setText("正在重启电脑服务…")
            self.lb_sub.setText("看门狗将自动恢复；恢复后请重新刷新或扫码")
            QMessageBox.information(self, "已提交重启", "重启请求已发送，服务恢复后手机可重新连接。")
        except Exception as e:
            QMessageBox.warning(self, "重启失败", "无法写入看门狗请求：\n%s" % e)

    def set_waiting(self):
        self.connected = False
        self.closing = False
        self.lb_tip.setText("等待手机扫码连接…")
        self.lb_sub.setText("扫完并连接成功后，本窗口会自动关闭")
        self.lb_qr.setStyleSheet(
            "background:#ffffff; padding:12px; border:2px solid #232836; border-radius:6px;")

    def mark_connected(self, status=None):
        if self.closing:
            return
        status = status or {}
        self.connected = True
        self.closing = True
        self.qr_overlay.hide()
        self.btn_refresh.setEnabled(True)
        peer = status.get("peer") or "手机"
        self.lb_tip.setText("✓ 扫码连接成功")
        if status.get("active"):
            self.lb_sub.setText("%s 已接入，正在传输语音" % peer)
        else:
            self.lb_sub.setText("%s 已接入，窗口即将自动关闭" % peer)
        self.lb_qr.setStyleSheet(
            "background:#ffffff; padding:12px; border:2px solid #43e083; border-radius:6px;")
        QTimer.singleShot(1100, self.hide)

    def update_live(self, status):
        if not self.isVisible():
            return
        if status.get("phone_connected", status.get("connected")):
            if not self.connected:
                self.mark_connected(status)
            elif not self.closing:
                self.lb_sub.setText("手机已连接 · %s" % (status.get("peer") or ""))
        elif not self.closing:
            self.connected = False
            self.lb_tip.setText("等待手机扫码连接…")
            self.lb_sub.setText("外网连接时，请确认手机蒲公英已连接且与电脑在同一组网")

    def open_page(self):
        webbrowser.open("https://%s:%s/" % (self.info["ip"], self.info["port"]))

    def show_near_tray(self):
        self.set_waiting()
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
    tray = QSystemTrayIcon(tray_icon(False, False), app)
    tray.setToolTip("MALIVE：等待手机连接")
    menu = QMenu()
    act_status = QAction("状态：等待手机连接", menu)
    act_status.setEnabled(False)
    act_show = QAction("显示二维码", menu)
    act_show.triggered.connect(wake_or_boot)
    act_page = QAction("打开手机页面", menu)
    act_page.triggered.connect(lambda: win.open_page())
    act_refresh = QAction("立即刷新状态/二维码", menu)
    act_restart = QAction("重启电脑服务", menu)
    act_quit = QAction("退出", menu)
    act_quit.triggered.connect(app.quit)
    menu.addAction(act_status)
    menu.addSeparator()
    menu.addAction(act_show)
    menu.addAction(act_page)
    menu.addAction(act_refresh)
    menu.addAction(act_restart)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)

    def on_tray_activated(reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            wake_or_boot()

    tray.activated.connect(on_tray_activated)
    tray.show()

    live = {"connected": False, "phone": False, "connecting": False,
            "active": False, "known": False, "phase": 0, "errors": 0}

    def render_tray():
        connected = live["connected"]
        connecting = live["connecting"]
        talking = live["active"]
        pulse = talking
        tray.setIcon(tray_icon(connected, talking, pulse, connecting))
        if talking:
            text = "MALIVE：正在传输语音"
            status_text = "状态：正在传输语音"
        elif connected:
            text = "MALIVE：已连接"
            status_text = "状态：已连接"
        elif connecting:
            text = "MALIVE：正在连接目标电脑"
            status_text = "状态：正在连接目标电脑…"
        else:
            text = "MALIVE：等待手机连接"
            status_text = "状态：等待手机扫码连接"
        tray.setToolTip(text)
        act_status.setText(status_text)

    def on_connected(status):
        peer = status.get("peer") or "手机"
        render_tray()
        if win.isVisible():
            win.mark_connected(status)
        tray.showMessage("MALIVE 已连接", "%s 扫码连接成功" % peer,
                         QSystemTrayIcon.Information, 2200)

    def on_disconnected():
        render_tray()
        if win.isVisible():
            win.update_live({"connected": False})

    def poll_status():
        if not state["ready"]:
            return
        try:
            status = json.loads(api_get("/api/tray", 1.0).decode("utf-8"))
            live["errors"] = 0
            phone = bool(status.get("phone_connected", status.get("connected")))
            route = bool(status.get("route_connected", status.get("connected")))
            connected = phone or route
            connecting = bool(status.get("connecting"))
            active = bool(status.get("active"))
            was_phone = live["phone"]
            live["phone"] = phone
            live["connected"] = connected
            live["connecting"] = connecting
            live["active"] = active
            live["known"] = True
            if phone and not was_phone:
                on_connected(status)
            elif not phone and was_phone:
                on_disconnected()
            if win.isVisible():
                win.update_live(status)
            render_tray()
        except Exception:
            # 服务重启瞬间不立刻把图标打成失败态，连续 5 次失败再回到灰色。
            live["errors"] += 1
            if live["errors"] >= 5:
                live["connected"] = False
                live["phone"] = False
                live["connecting"] = False
                live["active"] = False
                render_tray()

    status_timer = QTimer(app)
    status_timer.timeout.connect(poll_status)
    status_timer.start(1000)
    act_refresh.triggered.connect(poll_status)
    act_restart.triggered.connect(win.confirm_restart_service)

    icon_timer = QTimer(app)
    icon_timer.timeout.connect(lambda: (live.__setitem__("phase", live["phase"] + 1), render_tray()))
    icon_timer.start(650)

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

    def on_restart(icon, item):
        try:
            request_service_restart("pc-pystray")
            icon.notify("MALIVE 服务将在约 10～30 秒内自动重启", "重启请求已提交")
        except Exception as e:
            icon.notify(str(e)[:160], "重启失败")

    def on_quit(icon, item):
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem("显示本机二维码", on_qr, default=True),
        pystray.MenuItem("打开手机页面", on_page),
        pystray.MenuItem("重启电脑服务", on_restart),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", on_quit),
    )
    icon = pystray.Icon("Malink", ic, "Malink 客户端（右键菜单 / 左键出码）", menu)
    sys_log("启动 pystray 降级托盘; " + (wincompat.log_line() if wincompat else "no wincompat"))
    icon.run()


def run():
    hide_console_window()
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