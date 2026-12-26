# -*- coding: utf-8 -*-
"""Malink Windows 版本适配层：按系统版本细化设置。

覆盖：Windows 7 SP1 / Server 2008 R2 / 8 / 8.1 / Server 2012 / 2012 R2 /
      10 / 11 / Server 2016 / 2019 / 2022 / 2025，以及更高版本（Win12 等）。

各版本差异点：
- 托盘后端：Win10/Server2016 及以上用 PySide6（Qt6 只支持 Win10+）；
  Win7 / 2008 R2 / 2012 / 2012 R2 / 8.1 用 pystray + Pillow 降级（需 Python 3.8.x 32/64 位）。
- 开机自启：全部版本统一放「启动」文件夹快捷方式（Win7 起通用，不依赖计划任务/管理员）。
  Win7 无「启动应用」注册接口，不写 UWP 启动项。
- 防火墙：Vista 起同一条 netsh advfirewall 命令。
- 编码：Win7 控制台默认 GBK，脚本统一 chcp 65001 + PYTHONUTF8=1，避免中文乱码。
- TLS：Win7/Server2008 R2 需系统已装 KB3140245 并启用 TLS1.2（本机自签证书客户端不校验证书，不影响使用）。
"""
import platform
import sys

SERVER_NAMES = {
    6001: "Windows Server 2008",
    6002: "Windows Server 2008 SP2",
    7600: "Windows Server 2008 R2",
    7601: "Windows Server 2008 R2 SP1",
    9200: "Windows Server 2012",
    9600: "Windows Server 2012 R2",
    10240: "Windows 10 1507 / Server 2016 TP",
    14393: "Windows 10 1607 / Server 2016",
    17763: "Windows 10 1809 / Server 2019",
    20348: "Windows Server 2022",
    26100: "Windows 11 24H2 / Server 2025",
}

WIN_NAMES = {
    7600: "Windows 7 (无 SP1)",
    7601: "Windows 7 SP1",
    9200: "Windows 8",
    9600: "Windows 8.1",
}


def _reg():
    try:
        import winreg
        return winreg
    except Exception:
        return None


def detect():
    """返回系统画像 dict：product/build/tier/tray_backend/startup/firewall/notes"""
    info = {"product": platform.platform(), "build": 0, "major": 0, "minor": 0,
            "is_server": False, "tier": "unsupported", "tray_backend": "pystray",
            "startup": "startup_folder", "notes": []}
    if sys.platform != "win32":
        info["product"] = platform.platform() or "non-windows"
        info["tier"] = "non-windows"
        return info
    wr = _reg()
    build = major = minor = 0
    product = ""
    install_type = ""
    if wr:
        try:
            with wr.OpenKey(wr.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
                def q(name):
                    try:
                        return wr.QueryValueEx(k, name)[0]
                    except Exception:
                        return None
                b = q("CurrentBuildNumber")
                build = int(b) if b else 0
                mj = q("CurrentMajorVersionNumber")
                mn = q("CurrentMinorVersionNumber")
                major = int(mj) if mj is not None else (6 if build < 10000 else 10)
                minor = int(mn) if mn is not None else (1 if build < 10000 else 0)
                product = q("ProductName") or ""
                install_type = q("InstallationType") or ""
        except Exception:
            pass
    if not build:
        try:
            v = sys.getwindowsversion()
            build, major, minor = v.build, v.major, v.minor
        except Exception:
            pass
    is_server = ("server" in install_type.lower()) or ("server" in product.lower())
    # 版本名
    if is_server:
        name = SERVER_NAMES.get(build) or ("Windows Server (Build %d)" % build)
    elif build >= 22000:
        name = "Windows 11 (Build %d)" % build
    elif build >= 10240:
        name = "Windows 10 (Build %d)" % build
    elif build in WIN_NAMES:
        name = WIN_NAMES[build]
    elif build >= 7601:
        name = "Windows (Build %d)" % build
    else:
        name = product or ("Windows (Build %d)" % build)
    # 分级：modern = Win10 / Server2016 (build>=10240)；legacy = Win7 SP1 ~ 8.1 / 2008R2~2012R2；其余不支持
    if build >= 10240:
        tier = "modern"
    elif build >= 7601:
        tier = "legacy"
    else:
        tier = "unsupported"
    info.update({"name": name, "build": build, "major": major, "minor": minor,
                 "is_server": is_server, "tier": tier})
    if tier == "modern":
        info["tray_backend"] = "pyside6"
        info["notes"].append("Win10/11/Server2016+：PySide6 托盘客户端 + 启动文件夹自启；Win11 托盘图标可能收在 ^ 折叠区，拖到任务栏固定即可")
    elif tier == "legacy":
        info["tray_backend"] = "pystray"
        info["notes"].append("Win7/2008R2/2012/2012R2/8.1：PySide6(Qt6) 不支持，自动降级 pystray 托盘（需 Python 3.7/3.8，不能用 3.13）")
        info["notes"].append("Win7 需已装 SP1；控制台中文用 chcp 65001 + PYTHONUTF8=1；防火墙命令与 Win10 相同")
    else:
        info["notes"].append("低于 Win7 SP1 或未知系统：未适配，请升级或改用其他电脑")
    return info


def log_line():
    i = detect()
    return "系统适配: %s | build %s | 级别=%s | 托盘=%s | 自启=%s" % (
        i.get("name"), i.get("build"), i.get("tier"), i.get("tray_backend"), i.get("startup"))


def firewall_hint(port=8443):
    return ('netsh advfirewall firewall add rule name="Malink" dir=in action=allow '
            'protocol=TCP localport=%d' % port)


if __name__ == "__main__":
    i = detect()
    for k in ("name", "build", "is_server", "tier", "tray_backend", "startup", "notes"):
        print(k, "=", i.get(k))
    print(firewall_hint())