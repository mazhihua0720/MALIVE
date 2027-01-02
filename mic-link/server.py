# -*- coding: utf-8 -*-
"""Malink 多电脑版：手机当任意一台电脑的无线麦克风
手机浏览器 --WSS--> 入口电脑 --(局域网转发)--> 被选中的电脑 --> CABLE Input
电脑自动发现 + 手机扫电脑二维码手动添加（可改名），一键切换接收电脑。
运行: python server.py [--port 8443] [--name 电脑名]
"""
import asyncio, json, ssl, socket, ipaddress, datetime, pathlib, queue, sys, io, struct, time, collections, traceback
from urllib.parse import urlparse, parse_qs, quote
import numpy as np
import sounddevice as sd
import micpipe
from websockets.asyncio.server import serve
from websockets.asyncio.client import connect as ws_connect
from websockets.exceptions import ConnectionClosed
from http import HTTPStatus

FROZEN = bool(getattr(sys, "frozen", False))
BASE = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).resolve().parent))
RATE_IN = 16000
RATE_OUT = 48000
CHUNK = 480
PORT = 8443
NAME = None
BEACON_PORT = 8446

state = {"active": False, "mode": "ptt", "priming": False, "codec": "pcm", "owner": None, "peer": ""}
LIVE = {}   # 在线的非中继连接：cid -> conn（conn["codec"] 记录它 hello 协商的编码，conn["ts"] 为连接时刻）
RXSTAT = {"seq": None, "count": 0}
PREBUFFER = 4800
audio_q = queue.Queue(maxsize=120)
reservoir = np.zeros(0, dtype=np.int16)
PIPE = None
AUDIO = {"ok": False, "device": "", "error": "", "attempts": 0, "last_recover": 0.0}
audio_stream = None
audio_lock = None


def start_pipe():
    global PIPE
    stop_pipe()
    if state["codec"] != "opus":
        return
    PIPE = micpipe.OpusPipeline(audio_q)
    PIPE.start()
    print("[音频] Opus 管道启动（RNNoise AI 降噪 + AGC）")


def stop_pipe():
    global PIPE
    if PIPE is not None:
        print("[音频] 管道统计 帧=%d 缺口=%d 丢=%d 声卡欠载=%d 按下到首PCM=%s ms" % (
            PIPE.frames, PIPE.gaps, PIPE.drops, state.get("under", 0),
            round((PIPE.pcm_t - PIPE.press_t) * 1000) if PIPE.pcm_t and PIPE.press_t else "-"))
        state["under"] = 0
        PIPE.stop()
        PIPE = None

NET = {"id": None, "name": None, "ip": None, "peers": {}, "target": None,
       "relay": None, "relay_task": None, "via": None, "signal_nodes": {}}

# ---- 多路径热备（make-before-break）：主链路 + 热备链路同时在线，主断秒切 ----
LINK = {"target": None, "gen": 0, "routes": [], "active": None, "standby": None,
        "win": collections.deque(maxlen=100), "wake": None,
        "switches": 0, "switch_log": collections.deque(maxlen=12),
        "force": set()}
# 入口电脑转发给目标电脑时维护的"当前会话状态"，切换链路时用 takeover 同步过去
CTRL = {"codec": "pcm", "rate": 48000, "mode": "ptt", "active": False}


def central_host():
    return CENTRAL.split("://", 1)[-1].rstrip("/") if CENTRAL else ""


def find_output_device():
    """找虚拟声卡的"输出（播放）端"，手机声音写进去后由虚拟声卡"录音端"给 AI 软件用。
    Windows: VB-Cable 的 CABLE Input；macOS: BlackHole / Loopback / Soundflower。"""
    hosts = sd.query_hostapis()
    wanted = ("CABLE Input", "BlackHole", "Loopback Audio", "Soundflower", "VB-Cable")
    candidates = []
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] <= 0:
            continue
        nm = d["name"]
        for rank, key in enumerate(wanted):
            if key.lower() in nm.lower():
                candidates.append((rank, i, nm, hosts[d["hostapi"]]["name"]))
                break
    candidates.sort(key=lambda x: x[0])
    for rank, i, nm, api in candidates:
        if "WASAPI" in api or "CoreAudio" in api or "Core Audio" in api:
            return i, nm + " [" + api + "]"
    if candidates:
        _, i, nm, api = candidates[0]
        return i, nm + " [" + api + "]"
    return None, None


def open_audio_stream():
    """打开虚拟声卡输出流。设备缺失/被占用时不拖垮 HTTP/WebSocket 主服务，
    由 audio_supervisor 后续重试，并通过 /api/health 暴露错误。"""
    global audio_stream
    AUDIO["attempts"] = int(AUDIO.get("attempts", 0)) + 1
    try:
        dev, name = find_output_device()
        if dev is None:
            AUDIO.update({
                "ok": False,
                "device": "",
                "error": "未找到 CABLE Input/VB-Cable 等虚拟声卡输出设备",
            })
            return None

        old = audio_stream
        audio_stream = None
        if old is not None:
            try:
                old.stop()
                old.close()
            except Exception:
                pass

        stream = sd.OutputStream(samplerate=RATE_OUT, channels=1, dtype="int16",
                                 device=dev, blocksize=CHUNK,
                                 callback=callback, latency="low")
        stream.start()
        audio_stream = stream
        AUDIO.update({
            "ok": True,
            "device": name,
            "error": "",
            "last_recover": time.time(),
        })
        print("[音频] 输出设备已就绪:", name)
        return stream
    except Exception as e:
        AUDIO.update({"ok": False, "device": "", "error": "%s: %s" % (type(e).__name__, e)})
        print("[音频] 输出流启动失败，主服务继续运行，稍后自动重试:", AUDIO["error"])
        try:
            if audio_stream is not None:
                audio_stream.close()
        except Exception:
            pass
        audio_stream = None
        return None


async def audio_supervisor():
    """设备拔出、驱动重启或独占释放后自动重建输出流。"""
    global audio_lock
    if audio_lock is None:
        audio_lock = asyncio.Lock()
    last_fail = 0.0
    while True:
        try:
            unhealthy = (
                audio_stream is None or
                getattr(audio_stream, "stopped", False) or
                not getattr(audio_stream, "active", True)
            )
            if unhealthy and time.time() - last_fail >= 8:
                async with audio_lock:
                    await asyncio.to_thread(open_audio_stream)
                    if not AUDIO.get("ok"):
                        last_fail = time.time()
        except Exception as e:
            last_fail = time.time()
            print("[音频] 自愈守护异常:", type(e).__name__, e)
        await asyncio.sleep(5 if AUDIO.get("ok") else 15)


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def local_ipv4_addresses():
    """枚举本机 IPv4；没有 psutil 时用默认路由和蒲公英网段路由兜底。"""
    ips = {"127.0.0.1"}
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for addr in addrs:
                if getattr(addr, "family", None) == socket.AF_INET:
                    ip = addr.address
                    if ip and not ip.startswith("169.254."):
                        ips.add(ip)
    except Exception:
        pass
    for target in ("8.8.8.8", "172.16.0.1", "10.8.0.1"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("169.254."):
                ips.add(ip)
        except Exception:
            pass
        finally:
            s.close()
    return sorted(ips)


def external_ip():
    """外网配对优先使用蒲公英/SD-WAN 虚拟网卡地址，其次使用默认出口地址。"""
    try:
        import psutil
        keywords = ("oray", "pgy", "sdwan", "vpn", "tailscale", "wireguard", "tun", "tap")
        for name, addrs in psutil.net_if_addrs().items():
            low = str(name).lower()
            if any(k in low for k in keywords):
                for addr in addrs:
                    if getattr(addr, "family", None) == socket.AF_INET:
                        ip = addr.address
                        if ip and not ip.startswith(("127.", "169.254.")):
                            return ip
    except Exception:
        pass
    for target in ("172.16.0.1", "10.8.0.1"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith(("127.", "169.254.")):
                return ip
        except Exception:
            pass
        finally:
            s.close()
    return lan_ip()


def ensure_cert(ip):
    cert_p, key_p = BASE / "cert.pem", BASE / "key.pem"
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    need_generate = not (cert_p.exists() and key_p.exists())
    if not need_generate:
        try:
            old_cert = x509.load_pem_x509_certificate(cert_p.read_bytes())
            san = old_cert.extensions.get_extension_for_class(
                x509.SubjectAlternativeName).value
            san_ips = set(san.get_values_for_type(x509.IPAddress))
            if ipaddress.ip_address(ip) not in san_ips:
                need_generate = True
        except Exception:
            need_generate = True

    if not need_generate:
        return cert_p, key_p

    if key_p.exists():
        try:
            key = serialization.load_pem_private_key(key_p.read_bytes(), password=None)
        except Exception:
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "MALIVE")])
    san = [x509.DNSName("localhost")]
    for item in sorted(set(local_ipv4_addresses() + [ip])):
        try:
            san.append(x509.IPAddress(ipaddress.ip_address(item)))
        except Exception:
            pass
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .sign(key, hashes.SHA256()))
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_p.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))
    print("已更新自签名证书 SAN：%s" % ip)
    return cert_p, key_p


def load_static_peers():
    p = BASE / "pcs.json"
    if not p.exists():
        return
    try:
        for d in json.loads(p.read_text(encoding="utf-8")):
            d["static"] = True
            d["online"] = False
            d["live"] = False
            d["seen"] = datetime.datetime.now().timestamp()
            NET["peers"][d["id"]] = d
    except Exception as e:
        print("读取 pcs.json 失败:", e)


def save_static_peers():
    lst = [{k: p[k] for k in ("id", "name", "ip", "port")}
           for p in NET["peers"].values() if p.get("static")]
    (BASE / "pcs.json").write_text(json.dumps(lst, ensure_ascii=False, indent=1),
                                   encoding="utf-8")


def resample_16k_to_48k(pcm):
    if len(pcm) == 0:
        return pcm
    x = np.arange(len(pcm), dtype=np.float32)
    xi = np.linspace(0, len(pcm) - 1, len(pcm) * 3, dtype=np.float32)
    return np.interp(xi, x, pcm.astype(np.float32)).astype(np.int16)


def drain_queue():
    while True:
        try:
            audio_q.get_nowait()
        except queue.Empty:
            break


async def _release_pipe_later(delay=2.5):
    """连接断开后不立刻销毁 Opus 管道：保留 2.5 秒热备，等热备/兜底通道接管；
    超时仍无人接管才真正释放（停 ffmpeg 子进程），避免切换瞬间冷启动造成断音"""
    await asyncio.sleep(delay)
    if state.get("owner") is None and not state["active"]:
        stop_pipe()


def callback(outdata, frames, time_info, status):
    global reservoir
    if not state["active"]:
        outdata[:] = 0
        reservoir = np.zeros(0, dtype=np.int16)
        return
    need = PREBUFFER if state["priming"] else frames
    while len(reservoir) < need:
        try:
            chunk = audio_q.get_nowait()
        except queue.Empty:
            break
        reservoir = np.concatenate([reservoir, chunk])
    if state["priming"]:
        if len(reservoir) >= PREBUFFER:
            state["priming"] = False
        else:
            outdata[:] = 0
            return
    n = min(len(reservoir), frames)
    outdata[:n, 0] = reservoir[:n]
    if n < frames:
        outdata[n:, 0] = 0
        state["under"] = state.get("under", 0) + 1
    reservoir = reservoir[n:]


def local_write():
    return NET["target"] in (None, NET["id"])


async def tcp_rtt(ip, port, timeout=0.8):
    t0 = time.monotonic()
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
        w.close()
        return (time.monotonic() - t0) * 1000.0
    except Exception:
        return None


async def rank_relays(target_id, limit=3, skip=None):
    """就近中继候选：局域网在线电脑 + 总服务器信令下发的节点（不含本机与目标），
    逐个实测 TCP 往返时延，按就近排序返回前 limit 个"""
    skip = skip or set()
    cands = {}
    for pid, p in NET["peers"].items():
        if pid in (target_id, NET["id"]) or pid in skip:
            continue
        if p.get("ip") and p.get("port"):
            cands[pid] = (p["ip"], int(p["port"]), p.get("name") or pid, "lan")
    for nid, n in NET["signal_nodes"].items():
        if nid in (target_id, NET["id"]) or nid in cands or nid in skip:
            continue
        if n.get("ip") and n.get("port"):
            cands[nid] = (n["ip"], int(n["port"]), n.get("name") or nid, "wan")
    if not cands:
        return []

    async def probe(pid, v):
        ip, port, name, kind = v
        ms = await tcp_rtt(ip, port)
        return (ms, pid, ip, port, name, kind)

    res = await asyncio.gather(*[probe(pid, v) for pid, v in cands.items()])
    ok = [r for r in res if r[0] is not None]
    ok.sort(key=lambda r: r[0])
    return ok[:limit]


async def build_routes(target_id, ip, port):
    """候选路径按优先级：直连 → 就近中继(最多3个) → 总服务器兜底中继。
    总服务器平时只做信令；只有直连和就近中继都不可用时才临时当媒体中继。"""
    force = LINK["force"]
    routes = []
    if "no-direct" not in force:
        routes.append({"key": "direct", "uri": "wss://%s:%d/relay" % (ip, port),
                       "via": None, "kind": "direct"})
    if "no-relay" not in force:
        for ms, pid, rip, rport, rname, kind in await rank_relays(target_id, 3):
            routes.append({"key": "relay:" + pid,
                           "uri": "wss://%s:%d/relay?to=%s:%d" % (rip, rport, ip, port),
                           "via": {"id": pid, "name": rname, "ms": round(ms), "kind": kind},
                           "kind": "relay"})
    if CENTRAL and "no-central" not in force and target_id in NET["signal_nodes"]:
        routes.append({"key": "central",
                       "uri": "wss://%s/relay?to=%s" % (central_host(), quote(target_id, safe="")),
                       "via": {"id": "central", "name": "主服务器(兜底)", "ms": None, "kind": "central"},
                       "kind": "central"})
    if "central-first" in force:
        routes.sort(key=lambda r: 0 if r["kind"] == "central" else 1)
    if "relay-first" in force:
        routes.sort(key=lambda r: {"relay": 0, "direct": 1, "central": 2}.get(r["kind"], 1))
    if "central-only" in force:
        routes = [r for r in routes if r["kind"] == "central"]
    return routes


def _trim_win(rx):
    w = LINK["win"]
    while w:
        seq, _m = w[0]
        if seq is not None and seq <= rx:
            w.popleft()
        else:
            break


def _wake():
    ev = LINK.get("wake")
    if ev is not None:
        ev.set()


def _log_switch(reason, link):
    info = {"t": datetime.datetime.now().strftime("%H:%M:%S"), "reason": reason,
            "kind": link["route"]["kind"],
            "via": (link["via"] or {}).get("name") or "直连",
            "ms": (link["via"] or {}).get("ms"),
            "uri": link["route"]["uri"]}
    LINK["switch_log"].append(info)
    print("[切换] %s → 路径=%s 经由=%s (%sms)" % (
        reason, info["kind"], info["via"], info["ms"] if info["ms"] is not None else "-"))


def _activate(link, reason):
    LINK["active"] = link
    LINK["switches"] += 1
    link["ready"] = asyncio.Event()
    NET["relay"] = link["ws"]
    NET["via"] = link["via"]
    _log_switch(reason, link)
    asyncio.create_task(_takeover_and_replay(link))


def _mark_dead(link):
    if not link.get("alive"):
        return
    link["alive"] = False
    try:
        asyncio.create_task(link["ws"].close())
    except Exception:
        pass
    if LINK["active"] is link:
        LINK["active"] = None
        NET["relay"] = None
        NET["via"] = None
        sb = LINK["standby"]
        if sb and sb["alive"]:
            LINK["standby"] = None
            _activate(sb, "主链路中断，热备秒切")
    _wake()


async def _takeover_and_replay(link):
    """新主链路：先 takeover 同步会话状态，再按序重放未确认的音频帧（不丢话）"""
    async with link["lock"]:
        if not link["alive"] or LINK["active"] is not link:
            return
        try:
            await link["ws"].send(json.dumps({
                "type": "takeover", "codec": CTRL["codec"], "rate": CTRL["rate"],
                "mode": CTRL["mode"], "active": CTRL["active"]}, ensure_ascii=False))
            for _seq, msg in list(LINK["win"]):
                await link["ws"].send(msg)
            link["ready"].set()
        except Exception as e:
            print("[切换] takeover 发送失败:", e)
            _mark_dead(link)


async def _link_reader(link):
    ws = link["ws"]
    try:
        async for raw in ws:
            if not isinstance(raw, str):
                continue
            try:
                d = json.loads(raw)
            except Exception:
                continue
            if d.get("type") == "hb_ack":
                link["last_ack"] = time.monotonic()
                rx = d.get("rx")
                link["rx"] = rx
                if LINK["active"] is link and isinstance(rx, int):
                    _trim_win(rx)
    except Exception:
        pass
    _mark_dead(link)


async def _link_hb(link):
    while link["alive"]:
        await asyncio.sleep(0.35)
        if not link["alive"]:
            break
        try:
            await link["ws"].send(json.dumps({"type": "hb", "t": round(time.time(), 3)}))
        except Exception:
            break
        if time.monotonic() - link["last_ack"] > 1.5:
            print("[心跳] 链路 %.1fs 无应答，判定中断" % (time.monotonic() - link["last_ack"]))
            break
    _mark_dead(link)


async def _link_connect(route):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        ws = await asyncio.wait_for(
            ws_connect(route["uri"], ssl=ctx, max_size=2 ** 20,
                       ping_interval=None, close_timeout=1), 2.0)
    except Exception as e:
        print("[路由] 连接失败:", route["key"], e)
        return None
    link = {"ws": ws, "route": route, "via": route["via"], "alive": True,
            "last_ack": time.monotonic(), "rx": None, "lock": asyncio.Lock(),
            "reader": None, "hb": None}
    try:
        await ws.send(json.dumps({"type": "hello", "codec": CTRL["codec"],
                                  "rate": CTRL["rate"], "standby": True}))
    except Exception:
        link["alive"] = False
        try:
            await ws.close()
        except Exception:
            pass
        return None
    link["reader"] = asyncio.create_task(_link_reader(link))
    link["hb"] = asyncio.create_task(_link_hb(link))
    return link


async def _close_links():
    for k in ("active", "standby"):
        lk = LINK[k]
        if lk:
            lk["alive"] = False
            for t in (lk.get("reader"), lk.get("hb")):
                if t:
                    t.cancel()
            try:
                await lk["ws"].close()
            except Exception:
                pass
            LINK[k] = None
    NET["relay"] = None
    NET["via"] = None


async def relay_send(msg):
    """向接收电脑发消息：走当前主链路（热备已在线，失败立刻切）；音频帧进重放窗口"""
    is_bin = isinstance(msg, (bytes, bytearray))
    if is_bin:
        b = bytes(msg)
        seq = struct.unpack("<I", b[:4])[0] if len(b) > 4 else None
        LINK["win"].append((seq, b))
    link = LINK["active"]
    if link and link["alive"]:
        try:
            rdy = link.get("ready")
            if rdy is not None and not rdy.is_set():
                await asyncio.wait_for(rdy.wait(), 0.6)
            async with link["lock"]:
                if not link["alive"]:
                    raise ConnectionError("link dead")
                await link["ws"].send(msg)
            return
        except Exception:
            _mark_dead(link)
            link = LINK["active"]
            if link and link["alive"]:
                rdy = link.get("ready")
                try:
                    if rdy is not None and not rdy.is_set():
                        await asyncio.wait_for(rdy.wait(), 0.6)
                    async with link["lock"]:
                        await link["ws"].send(msg)
                    return
                except Exception:
                    _mark_dead(link)
    sb = LINK["standby"]
    if sb and sb["alive"] and LINK["active"] is None:
        LINK["standby"] = None
        _activate(sb, "发送失败，热备秒切")
    # 暂时无可用链路：音频留在重放窗口，链路恢复后自动补发


async def relay_loop(ip, port, target_id):
    """多路径管理器：始终保持 主链路 + 热备链路 两条同时在线；主断立即切换并补发未确认帧"""
    LINK["gen"] += 1
    gen = LINK["gen"]
    LINK["active"] = None
    LINK["standby"] = None
    LINK["win"].clear()
    LINK["routes"] = []
    LINK["wake"] = asyncio.Event()
    wake = LINK["wake"]
    routes = []
    last_route = 0.0
    try:
        while NET["target"] == target_id and LINK["gen"] == gen:
            try:
                if not routes or time.monotonic() - last_route > 12:
                    routes = await build_routes(target_id, ip, port)
                    LINK["routes"] = [{"key": r["key"], "kind": r["kind"], "via": r["via"]} for r in routes]
                    last_route = time.monotonic()
                if LINK["active"] is None or not LINK["active"]["alive"]:
                    connected = False
                    for r in routes:
                        link = await _link_connect(r)
                        if link:
                            _activate(link, "建立链路" if LINK["switches"] == 0 else "重连恢复")
                            connected = True
                            break
                    if not connected:
                        wake.clear()
                        try:
                            await asyncio.wait_for(wake.wait(), 0.35)
                        except asyncio.TimeoutError:
                            pass
                        continue
                if LINK["standby"] is None or not LINK["standby"]["alive"]:
                    akey = LINK["active"]["route"]["key"]
                    for r in routes:
                        if r["key"] == akey:
                            continue
                        link = await _link_connect(r)
                        if link:
                            LINK["standby"] = link
                            print("[热备] 已就绪:", r["key"], (r["via"] or {}).get("name") or "直连")
                            break
            except Exception as e:
                print("[路由] 管理器异常:", e)
                await asyncio.sleep(0.3)
            wake.clear()
            try:
                await asyncio.wait_for(wake.wait(), 0.5)
            except asyncio.TimeoutError:
                pass
    finally:
        await _close_links()
        print("[路由] 转发通道关闭")


def _apply_local_ctrl():
    """切回本机时恢复手机当前会话，避免常开/按住状态在切换后丢失。"""
    state["codec"] = CTRL.get("codec", "pcm")
    state["mode"] = CTRL.get("mode", "ptt")
    state["active"] = bool(CTRL.get("active"))
    state["priming"] = state["active"]
    if state["active"]:
        if state["codec"] == "opus" and PIPE is None:
            start_pipe()
        if PIPE is not None:
            PIPE.press_t = time.monotonic()
            PIPE.pcm_t = None


async def select_target(tid):
    """切换接收电脑。远程链路是否真正就绪由 wait_target_route 轮询。"""
    target = tid or NET["id"]
    if target == NET["target"]:
        link = LINK.get("active")
        ready = target == NET["id"] or bool(link and link.get("alive"))
        return {"ok": True, "target": NET["target"] or NET["id"],
                "route_connected": ready, "route_kind": (link or {}).get("route", {}).get("kind") if link else "local",
                "via": NET.get("via")}

    if target != NET["id"] and target not in NET["peers"]:
        print("[路由] 目标不在线:", target)
        return {"ok": False, "target": NET["target"] or NET["id"],
                "route_connected": False, "route_kind": None, "via": NET.get("via")}

    prev_ctrl = dict(CTRL)
    old_link = LINK.get("active")
    if old_link and old_link.get("alive"):
        try:
            await asyncio.wait_for(
                old_link["ws"].send(json.dumps({"type": "release"})), timeout=1.0)
        except Exception:
            pass

    NET["target"] = target
    state["active"] = False
    drain_queue()
    stop_pipe()
    LINK["gen"] += 1
    LINK["active"] = None
    LINK["standby"] = None
    LINK["win"].clear()
    LINK["switches"] = 0
    LINK["switch_log"].clear()

    old_task = NET["relay_task"]
    NET["relay_task"] = None
    if old_task:
        old_task.cancel()
        try:
            await asyncio.wait_for(old_task, timeout=1.2)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
    await _close_links()
    NET["relay"] = None
    NET["via"] = None

    if target == NET["id"]:
        CTRL.update(prev_ctrl)
        _apply_local_ctrl()
        print("[路由] 接收电脑 = 本机")
        return {"ok": True, "target": NET["id"], "route_connected": True,
                "route_kind": "local", "via": None}

    p = NET["peers"][target]
    CTRL.update(prev_ctrl)
    print("[路由] 接收电脑 =", p["name"], p["ip"])
    NET["relay_task"] = asyncio.get_running_loop().create_task(
        relay_loop(p["ip"], p["port"], target))
    return {"ok": True, "target": target, "route_connected": False,
            "route_kind": None, "via": None}


async def wait_target_route(tid, timeout=3.0):
    """等待入口到目标电脑的中继 WebSocket 真正建立；本机直接就绪。"""
    if tid in (None, NET["id"]):
        return True, "local", None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if NET["target"] != tid:
            return False, None, NET.get("via")
        link = LINK.get("active")
        if link and link.get("alive"):
            ready = link.get("ready")
            if ready is None or ready.is_set():
                return True, link["route"].get("kind"), NET.get("via")
        await asyncio.sleep(0.12)
    return False, None, NET.get("via")


GEO = {}
try:
    GEO = json.loads((BASE / "geo.json").read_text(encoding="utf-8"))
except Exception:
    GEO = {}


def _geo_lookup(ip):
    import urllib.request
    try:
        with urllib.request.urlopen("http://ip-api.com/json/%s?fields=status,countryCode" % ip, timeout=4) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        if d.get("status") == "success":
            return d.get("countryCode")
    except Exception:
        pass
    try:
        with urllib.request.urlopen("https://ipwho.is/%s" % ip, timeout=4) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        if d.get("success"):
            return d.get("country_code")
    except Exception:
        pass
    return None


async def geo_cc(ip):
    """物理 IP 归属国家码：私网/查询失败返回 None（页面回退浏览器语言）；成功结果缓存"""
    if ip in GEO:
        return GEO[ip]
    import ipaddress
    try:
        priv = ipaddress.ip_address(ip).is_private
    except Exception:
        priv = True
    cc = None if priv else await asyncio.to_thread(_geo_lookup, ip)
    if cc is not None or priv:
        GEO[ip] = cc
        try:
            (BASE / "geo.json").write_text(json.dumps(GEO), encoding="utf-8")
        except Exception:
            pass
    return cc


VERSION = (BASE / "VERSION").read_text(encoding="utf-8").strip() if (BASE / "VERSION").exists() else "0.0.0"
BUILD = 20270102
CENTRAL = (BASE / "central.txt").read_text(encoding="utf-8").strip() if (BASE / "central.txt").exists() else ""
NO_UPDATE = FROZEN   # 打包成 APP（PyInstaller 冻结）后无法用 zip 覆盖自身，关闭自更新


def _device_id():
    """稳定设备号 did（收费/授权按电脑绑定用，跨 IP 变化不变）；存在用户目录，升级不丢。
    Windows 取 MachineGuid，macOS 取 IOPlatformUUID，Linux 取 /etc/machine-id，取不到则随机生成。"""
    import os
    if sys.platform == "win32":
        ddir = pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home()) / "Malink"
    else:
        ddir = pathlib.Path.home() / ".malink"
    try:
        ddir.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    p = ddir / "device_id.txt"
    try:
        if p.exists():
            v = p.read_text(encoding="utf-8").strip()
            if v:
                return v
    except Exception:
        pass
    v = ""
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as k:
                v = str(winreg.QueryValueEx(k, "MachineGuid")[0]).replace("-", "").lower()[:16]
        elif sys.platform == "darwin":
            import subprocess
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                                 capture_output=True, text=True, timeout=3).stdout
            for line in out.splitlines():
                if "IOPlatformUUID" in line:
                    v = line.split('"')[-2].replace("-", "").lower()[:16]
                    break
        elif pathlib.Path("/etc/machine-id").exists():
            v = pathlib.Path("/etc/machine-id").read_text(encoding="utf-8").strip()[:16]
    except Exception:
        v = ""
    if not v:
        import uuid
        v = uuid.uuid4().hex[:16]
    v = "pc-" + v
    try:
        p.write_text(v, encoding="utf-8")
    except Exception:
        pass
    return v


DID = _device_id()
MANIFEST_CACHE = None


def _http_get(url, timeout=8):
    import urllib.request
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with urllib.request.urlopen(url, timeout=timeout, context=ctx) as r:
        return r.read()


async def check_update():
    """总服务器清单→新版本下载→sha256 校验→暂存 mic-link.new→交执行器蓝绿替换+健康回滚"""
    global MANIFEST_CACHE
    if not CENTRAL or NO_UPDATE:
        return
    try:
        m = json.loads((await asyncio.to_thread(_http_get, CENTRAL.rstrip("/") + "/manifest.json")).decode("utf-8"))
        MANIFEST_CACHE = m
    except Exception as e:
        print("[更新] 清单拉取失败:", e)
        return
    ver = m.get("version") or "0.0.0"
    if ver == VERSION or not m.get("url"):
        return
    if not (BASE / "autoupdate.on").exists():
        print("[更新] 发现新版本", ver, "但未启用 autoupdate.on，跳过")
        return
    url = m["url"]
    if url.startswith("/"):
        url = CENTRAL.rstrip("/") + url
    try:
        blob = await asyncio.to_thread(_http_get, url, 60)
    except Exception as e:
        print("[更新] 下载失败:", e)
        return
    import hashlib
    import io
    import shutil
    import zipfile
    sha = hashlib.sha256(blob).hexdigest()
    if sha != (m.get("sha256") or ""):
        print("[更新] sha256 不符拒装:", sha)
        return
    newdir = BASE.parent / "mic-link.new"
    if newdir.exists():
        shutil.rmtree(newdir, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        z.extractall(newdir)
    cfg = {"dir": str(BASE), "bak": str(BASE.parent / "mic-link.bak"), "task": "Malink",
           "health": "https://127.0.0.1:%d/" % PORT,
           "log": str(BASE.parent / "update_apply.log")}
    (newdir / "apply.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    print("[更新] 已暂存", ver, "→ 交执行器蓝绿替换")
    import subprocess
    import shutil
    exe = shutil.which("pwsh") or shutil.which("powershell")
    if not exe:
        cand = pathlib.Path(sys.executable).resolve().parent.parent / "pwsh" / "pwsh.exe"
        exe = str(cand) if cand.exists() else "powershell.exe"
    subprocess.Popen([exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(newdir / "update_apply.ps1")],
                     creationflags=0x08000000 | 0x00000200)


async def update_task():
    await asyncio.sleep(6)
    while True:
        try:
            await check_update()
        except Exception as e:
            print("[更新] 异常:", e)
        await asyncio.sleep(3600)


async def central_task():
    """向总服务器登记本节点（纯信令）；接收 nodes 广播 → 供就近中继选路用。
    音频永远不经过总服务器：总服务器只下发节点名单，节点间自行直连/就近中继。"""
    if not CENTRAL:
        return
    from websockets.asyncio.client import connect as ws_connect
    uri = "wss://" + CENTRAL.split("://", 1)[-1].rstrip("/") + "/"
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    while True:
        try:
            async with ws_connect(uri, ssl=ctx, max_size=2 ** 20,
                                  ping_interval=20, ping_timeout=20) as cws:
                await cws.send(json.dumps({"type": "register", "role": "pc", "id": NET["id"],
                                           "name": NET["name"], "ip": NET["ip"], "port": PORT,
                                           "lan": NET["ip"], "version": VERSION, "did": DID},
                                          ensure_ascii=False))
                print("[信令] 已登记到总服务器 设备号:", DID)
                async def _ka():
                    try:
                        while True:
                            await asyncio.sleep(15)
                            await cws.send(json.dumps({"type": "ping", "t": round(time.time(), 3)}))
                    except Exception:
                        pass
                ka = asyncio.create_task(_ka())
                try:
                    async for _raw in cws:
                        try:
                            d = json.loads(_raw)
                        except Exception:
                            continue
                        if d.get("type") == "nodes":
                            old = len(NET["signal_nodes"])
                            NET["signal_nodes"] = {n["id"]: n for n in (d.get("nodes") or [])
                                                   if n.get("id") and n.get("id") != NET["id"]}
                            if len(NET["signal_nodes"]) != old:
                                print("[信令] 节点名单更新，共 %d 个（本机除外）" % len(NET["signal_nodes"]))
                finally:
                    ka.cancel()
        except Exception as e:
            print("[信令] 总服务器断开:", e)
        await asyncio.sleep(10)


def _takeover_local(cid, data, peer=""):
    """接管本机接收会话（来自任意一条 /relay、热备或主服务器兜底通道）"""
    state["owner"] = cid
    if peer:
        state["peer"] = peer
    newc = data.get("codec", "opus")
    if newc != state["codec"]:
        stop_pipe()
    state["codec"] = newc
    if newc == "opus" and PIPE is None:
        start_pipe()
    state["mode"] = data.get("mode", "ptt")
    was = state["active"]
    state["active"] = bool(data.get("active"))
    state["priming"] = state["active"] and not was
    if state["active"]:
        if PIPE is None:
            start_pipe()
        if PIPE is not None:
            if PIPE.press_t is None:
                PIPE.press_t = time.monotonic()
            PIPE.pcm_t = None
    else:
        drain_queue()
    print("[接管] 通道=%s 编码=%s 模式=%s 活跃=%s" % (cid, state["codec"], state["mode"], state["active"]))


def _feed_binary(conn, msg):
    """接收端统一喂帧：只有当前 owner 连接的数据才进 Opus/PCM 管道（热备连接不混音）"""
    if len(msg) > 4:
        try:
            conn["last_seq"] = struct.unpack("<I", bytes(msg[:4]))[0]
            RXSTAT["seq"] = conn["last_seq"]
        except Exception:
            pass
    RXSTAT["count"] += 1
    if state.get("owner") != conn["id"]:
        return
    if not state["active"]:
        return
    if state["codec"] == "opus":
        if PIPE is not None and len(msg) > 4:
            seq = struct.unpack("<I", bytes(msg[:4]))[0]
            PIPE.feed(seq, bytes(msg[4:]))
    else:
        pcm = np.frombuffer(msg, dtype=np.int16)
        up = resample_16k_to_48k(pcm)
        try:
            audio_q.put_nowait(up)
        except queue.Full:
            try:
                audio_q.get_nowait()
            except queue.Empty:
                pass
            try:
                audio_q.put_nowait(up)
            except queue.Full:
                pass


async def agent_proc(raw, conn, send):
    """主服务器兜底中继通道：把主服务器转发来的信令/音频当作一条虚拟 /relay 连接处理"""
    cid = conn["id"]
    if isinstance(raw, (bytes, bytearray)):
        _feed_binary(conn, raw)
        return
    try:
        data = json.loads(raw)
    except Exception:
        return
    t = data.get("type")
    if t == "hb":
        await send(json.dumps({"type": "hb_ack", "t": data.get("t"), "rx": conn["last_seq"]}))
        return
    if t == "hello":
        if data.get("standby"):
            await send(json.dumps({"type": "hello_ack"}))
            return
        if state.get("owner") != cid:
            _takeover_local(cid, {"codec": data.get("codec", "pcm"), "mode": state["mode"], "active": state["active"]}, "central-relay")
        print("[编码]", state["codec"], data.get("rate", ""))
        return
    if t == "takeover":
        _takeover_local(cid, data, "central-relay")
        await send(json.dumps({"type": "takeover_ack"}))
        return
    if state.get("owner") != cid:
        return
    if t == "ptt_start":
        drain_queue()
        state["active"] = True
        state["priming"] = True
        if PIPE is None:
            start_pipe()
        if PIPE is not None:
            PIPE.press_t = time.monotonic()
            PIPE.pcm_t = None
        print("[PTT] 按下，开始接收")
    elif t == "ptt_stop":
        state["active"] = False
        drain_queue()
        print("[PTT] 松开，立即静音（管道热备）")
    elif t == "mode":
        state["mode"] = data.get("mode", "ptt")
        state["active"] = (state["mode"] == "always")
        state["priming"] = state["active"]
        if state["active"]:
            if PIPE is None:
                start_pipe()
            if PIPE is not None:
                PIPE.press_t = time.monotonic()
                PIPE.pcm_t = None
        else:
            drain_queue()
        print("[模式]", state["mode"])


async def central_agent_task():
    """与总服务器保持常连反向通道（/agent）：跨网/NAT 下总服务器可把音频兜底转发到本机"""
    if not CENTRAL:
        return
    uri = "wss://%s/agent?id=%s" % (central_host(), quote(NET["id"], safe=""))
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    cid = "central-agent"
    while True:
        try:
            async with ws_connect(uri, ssl=ctx, max_size=2 ** 20,
                                  ping_interval=15, ping_timeout=10) as cws:
                conn = {"id": cid, "last_seq": None}
                print("[兜底] 主服务器中继通道已就绪")
                async for raw in cws:
                    try:
                        await agent_proc(raw, conn, cws.send)
                    except Exception as e:
                        print("[兜底] 处理异常:", e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print("[兜底] 主服务器通道断开:", e)
        finally:
            if state.get("owner") == cid:
                state["active"] = False
                state["owner"] = None
                drain_queue()
                asyncio.create_task(_release_pipe_later())
        await asyncio.sleep(3)


async def relay_hop(ws, to):
    """中继跳板：把下游（入口电脑/朋友）的完整消息流原样透传给目标电脑 /relay，
    双向转发、只做透传不做混音；任意一侧断开立即释放另一侧（不挂死）"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        up = await asyncio.wait_for(
            ws_connect("wss://%s/relay" % to, ssl=ctx, max_size=2 ** 20,
                       ping_interval=None, close_timeout=1), 2.0)
    except Exception as e:
        print("[中继] 上游连接失败，立即关闭下游:", to, e)
        try:
            await ws.close()
        except Exception:
            pass
        return
    print("[中继] 就近转发:", ws.remote_address, "→", to)

    async def fwd(src, dst):
        try:
            async for m in src:
                await dst.send(m)
        except Exception:
            pass

    t1 = asyncio.create_task(fwd(ws, up))
    t2 = asyncio.create_task(fwd(up, ws))
    try:
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        try:
            await ws.close()
        except Exception:
            pass
        try:
            await up.close()
        except Exception:
            pass
    finally:
        print("[中继] 转发结束，已释放:", to)


def _adopt_local(cid, conn, codec=None):
    """把当前会话所有权交给仍在线的连接 cid：同步编码并按需重建 Opus 管道，会话先回到静音。"""
    state["owner"] = cid
    if conn.get("peer"):
        state["peer"] = conn["peer"]
    state["active"] = False
    state["priming"] = False
    drain_queue()
    newcodec = codec or conn.get("codec") or "pcm"
    if newcodec != state["codec"]:
        stop_pipe()
    state["codec"] = newcodec
    if newcodec == "opus" and PIPE is None:
        start_pipe()
    print("[接管] 会话交给在线连接", cid, "编码=", state["codec"])


async def handler(ws):
    _u = urlparse(ws.request.path)
    is_relay = (_u.path == "/relay")
    hop_to = (parse_qs(_u.query).get("to") or [None])[0] if is_relay else None
    if hop_to:
        import re as _re
        if not _re.match(r"^\d{1,3}(\.\d{1,3}){3}:\d{1,5}$", hop_to):
            try:
                await ws.close()
            except Exception:
                pass
            return
        print("[+] 连接:", ws.remote_address, "(中继跳板 → 目标)")
        await relay_hop(ws, hop_to)
        return
    cid = id(ws)
    peer = ""
    try:
        peer = "%s:%s" % ws.remote_address
    except Exception:
        pass
    conn = {"id": cid, "last_seq": None, "codec": None, "ts": time.monotonic(), "peer": peer}
    if not is_relay:
        LIVE[cid] = conn
        if state.get("owner") is None:
            state["codec"] = "pcm"      # 每连接重置，hello 重新协商，避免跨会话串码
            stop_pipe()
        state["owner"] = cid
        state["peer"] = peer or state.get("peer", "")
    print("[+] 连接:", ws.remote_address, "(中继)" if is_relay else "(手机)")
    try:
        async for msg in ws:
            if isinstance(msg, (bytes, bytearray)):
                if is_relay:
                    _feed_binary(conn, msg)
                elif local_write():
                    _feed_binary(conn, msg)
                else:
                    await relay_send(msg)
                continue
            try:
                data = json.loads(msg)
            except Exception:
                continue
            t = data.get("type")
            if t == "hello" and not is_relay:
                conn["codec"] = data.get("codec", "pcm")
            if t == "ping":
                await ws.send(json.dumps({"type": "pong", "t": data.get("t")}))
                continue
            if t == "geo":
                cc = await geo_cc(ws.remote_address[0])
                await ws.send(json.dumps({"type": "geo", "cc": cc}))
                continue
            if t == "hb":
                await ws.send(json.dumps({"type": "hb_ack", "t": data.get("t"),
                                          "rx": conn["last_seq"]}))
                continue
            if t == "takeover" and is_relay:
                _takeover_local(cid, data, peer)
                await ws.send(json.dumps({"type": "takeover_ack"}))
                continue
            if t == "release" and is_relay:
                if state.get("owner") == cid:
                    state["active"] = False
                    state["owner"] = None
                    state["peer"] = ""
                    drain_queue()
                    asyncio.create_task(_release_pipe_later())
                try:
                    await ws.close()
                except Exception:
                    pass
                continue
            if t == "hello" and is_relay and data.get("standby"):
                await ws.send(json.dumps({"type": "hello_ack"}))
                continue
            if t in ("ptt_start", "ptt_stop", "mode", "hello"):
                if is_relay or local_write():
                    if state.get("owner") != cid:
                        # 热备连接不改变当前会话状态；但旧 owner 已断开（owner 为空）时，
                        # 仍在线的手机网页连接必须能直接接管，否则会被永久当成热备而无声
                        if is_relay or state.get("owner") is not None:
                            continue
                        _adopt_local(cid, conn, data.get("codec") if t == "hello" else None)
                    if t == "hello":
                        newcodec = data.get("codec", "pcm")
                        CTRL["codec"] = newcodec
                        CTRL["rate"] = data.get("rate", 48000)
                        if newcodec != state["codec"]:
                            stop_pipe()
                        state["codec"] = newcodec
                        if newcodec == "opus" and PIPE is None:
                            start_pipe()
                        print("[编码]", state["codec"], data.get("rate", ""))
                    elif t == "ptt_start":
                        CTRL["active"] = True
                        drain_queue()
                        state["active"] = True
                        state["priming"] = True
                        if PIPE is None:
                            start_pipe()
                        if PIPE is not None:
                            PIPE.press_t = time.monotonic()
                            PIPE.pcm_t = None
                        print("[PTT] 按下，开始接收")
                    elif t == "ptt_stop":
                        CTRL["active"] = False
                        state["active"] = False
                        drain_queue()
                        print("[PTT] 松开，立即静音（管道热备）")
                    else:
                        state["mode"] = data.get("mode", "ptt")
                        CTRL["mode"] = state["mode"]
                        state["active"] = (state["mode"] == "always")
                        CTRL["active"] = state["active"]
                        state["priming"] = state["active"]
                        if state["active"]:
                            if PIPE is None:
                                start_pipe()
                            if PIPE is not None:
                                PIPE.press_t = time.monotonic()
                                PIPE.pcm_t = None
                        else:
                            drain_queue()
                        print("[模式]", state["mode"])
                else:
                    # 入口电脑转发：同步目标会话状态到 CTRL，链路切换时用 takeover 恢复
                    if t == "hello":
                        CTRL["codec"] = data.get("codec", "pcm")
                        CTRL["rate"] = data.get("rate", 48000)
                    elif t == "ptt_start":
                        CTRL["active"] = True
                    elif t == "ptt_stop":
                        CTRL["active"] = False
                    elif t == "mode":
                        CTRL["mode"] = data.get("mode", "ptt")
                        CTRL["active"] = (CTRL["mode"] == "always")
                    await relay_send(msg)
    except ConnectionClosed:
        pass
    finally:
        if not is_relay:
            LIVE.pop(cid, None)
        if is_relay or local_write():
            if state.get("owner") == cid:
                state["active"] = False
                state["owner"] = None
                state["peer"] = ""
                drain_queue()
                if not is_relay and LIVE:
                    # 还有别的手机网页连接在线（例如切网/刷新时的旧页面）：直接交给最近连上的那条
                    ncid = max(LIVE, key=lambda k: LIVE[k]["ts"])
                    _adopt_local(ncid, LIVE[ncid])
                else:
                    asyncio.create_task(_release_pipe_later())
        print("[-] 断开，已静音", ws.remote_address)


def roster():
    target = NET["target"] or NET["id"]
    link = LINK.get("active")
    route = link.get("route") if link else None
    route_connected = target == NET["id"] or bool(link and link.get("alive"))
    target_name = NET["name"] if target == NET["id"] else (NET["peers"].get(target, {}).get("name") or target)
    pcs = [{"id": NET["id"], "name": NET["name"], "ip": NET["ip"],
            "port": PORT, "live": state["active"], "online": True, "self": True,
            "selected": target == NET["id"], "route_connected": target == NET["id"]}]
    for p in NET["peers"].values():
        selected = p["id"] == target
        pcs.append({"id": p["id"], "name": p["name"], "ip": p["ip"],
                    "port": p["port"], "live": p.get("live", False),
                    "online": p.get("online", True), "self": False,
                    "selected": selected,
                    "route_connected": selected and route_connected})
    pcs.sort(key=lambda x: (not x["self"], x["name"]))
    return {
        "target": target,
        "target_name": target_name,
        "route_connected": route_connected,
        "route_kind": route.get("kind") if route else ("local" if target == NET["id"] else None),
        "connecting": target != NET["id"] and not route_connected,
        "pcs": pcs,
    }


def tray_status():
    """供本机托盘轮询：区分手机连接、目标路由连接、正在传音三种状态。"""
    latest = None
    if LIVE:
        cid = max(LIVE, key=lambda k: LIVE[k].get("ts", 0))
        latest = LIVE[cid]
    target = NET.get("target") or NET["id"]
    link = LINK.get("active")
    route = link.get("route") if link else None
    route_connected = target == NET["id"] or bool(link and link.get("alive"))
    relay_connected = target != NET["id"] and bool(link and link.get("alive"))
    incoming_connected = state.get("owner") is not None
    phone_connected = bool(LIVE)
    # 本机空闲时 route_connected 只表示本地音频就绪，不能把托盘误判为已连接。
    connected = phone_connected or relay_connected or incoming_connected
    return {
        "connected": connected,
        "phone_connected": phone_connected,
        "route_connected": route_connected,
        "relay_connected": relay_connected,
        "incoming_connected": incoming_connected,
        "connecting": target != NET["id"] and not route_connected,
        "clients": len(LIVE),
        "active": bool(state.get("active")),
        "has_owner": state.get("owner") is not None,
        "peer": state.get("peer") or (latest or {}).get("peer", ""),
        "target": target,
        "target_name": NET["name"] if target == NET["id"] else NET["peers"].get(target, {}).get("name", ""),
        "route_kind": route.get("kind") if route else ("local" if target == NET["id"] else None),
        "name": NET.get("name", ""),
        "ip": NET.get("ip", ""),
        "external_ip": NET.get("external_ip", NET.get("ip", "")),
        "network_mode": "external-first",
        "port": PORT,
        "audio_ok": bool(AUDIO.get("ok")),
        "audio_device": AUDIO.get("device", ""),
        "audio_error": AUDIO.get("error", ""),
        "ts": time.time(),
    }


def is_private_control_peer(connection):
    """手动重启属于本机恢复动作，只允许本机/蒲公英/局域网等私网来源触发。"""
    try:
        host = connection.remote_address[0]
        if host in ("::1",):
            return True
        return ipaddress.ip_address(host).is_private
    except Exception:
        return False


def request_manual_restart(source="phone"):
    """写看门狗重启请求；Windows 看门狗会在数秒内消费并精确重启 server.py。"""
    tools_dir = pathlib.Path.home() / "tools"
    tools_dir.mkdir(parents=True, exist_ok=True)
    request_file = tools_dir / "malive_restart_request.json"
    payload = {
        "id": str(time.time_ns()),
        "requested_at": time.time(),
        "source": str(source)[:40],
        "port": PORT,
    }
    tmp_file = request_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp_file.replace(request_file)
    return payload


def qr_png():
    import qrcode
    payload = json.dumps({
        "malink": 1,
        "ip": NET["ip"],
        "external_ip": NET.get("external_ip", NET["ip"]),
        "port": PORT,
        "network": "external-vpn-or-public",
        "name": NET["name"],
    }, ensure_ascii=False)
    img = qrcode.make(payload, box_size=10, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


QR_PAGE = """<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Malink · 本机二维码</title><style>
body{margin:0;min-height:100vh;background:#0a0d13;color:#e9e4d8;display:flex;
flex-direction:column;align-items:center;justify-content:center;gap:14px;
font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
img{width:min(78vw,420px);border-radius:18px;background:#fff;padding:14px}
h1{font-size:22px;margin:0;letter-spacing:.06em}
p{color:#8a8f9c;font-size:13px;margin:0;letter-spacing:.08em}
</style></head><body>
<h1>__NAME__</h1><img src="/qr.png" alt="添加本机二维码">
<p>手机点 ＋ 扫此码：自动添加并切换，名称随码带入<br><span style="opacity:.65">Tap ＋ on your phone and scan: auto-add &amp; switch, name included</span></p>
</body></html>"""


def http_bytes(body, ctype):
    """二进制 HTTP 响应：自建 Response，避免 respond 遗留 Content-Length: 0"""
    from websockets.http11 import Response
    from websockets.datastructures import Headers
    h = Headers()
    h["Content-Type"] = ctype
    h["Content-Length"] = str(len(body))
    h["Cache-Control"] = "no-store"
    h["Connection"] = "close"
    return Response(HTTPStatus.OK, HTTPStatus.OK.phrase, h, body)


def access_log(connection, request, path):
    """记录手机侧关键请求；托盘高频轮询不写，避免日志被本机请求刷满。"""
    if path in ("/api/health", "/api/tray", "/api/stats", "/api/route", "/api/pcs", "/favicon.ico"):
        return
    try:
        peer = getattr(connection, "remote_address", None)
        ua = request.headers.get("User-Agent", "")[:160]
        line = "%s peer=%s method=%s path=%s ua=%s\n" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), peer, request.method, path[:300], ua)
        with (BASE / "access.log").open("a", encoding="utf-8") as fp:
            fp.write(line)
    except Exception:
        pass


async def process_request(connection, request):
    u = urlparse(request.path)
    access_log(connection, request, u.path)
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return None
    if u.path in ("/", "/index.html"):
        html = (BASE / "index.html").read_text(encoding="utf-8")
        resp = connection.respond(HTTPStatus.OK, html)
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/api/pcs":
        resp = connection.respond(HTTPStatus.OK, json.dumps(roster(), ensure_ascii=False))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        return resp
    if u.path == "/api/health":
        health = {
            "ok": True,
            "ts": time.time(),
            "port": PORT,
            "audio_ok": bool(AUDIO.get("ok")),
            "audio_device": AUDIO.get("device", ""),
            "audio_error": AUDIO.get("error", ""),
            "clients": len(LIVE),
        }
        resp = connection.respond(HTTPStatus.OK, json.dumps(health, ensure_ascii=False))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/api/tray":
        resp = connection.respond(HTTPStatus.OK, json.dumps(tray_status(), ensure_ascii=False))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/api/select":
        tid = (parse_qs(u.query).get("id") or [None])[0]
        result = await select_target(tid)
        if result.get("ok") and tid not in (None, NET["id"]):
            ready, kind, via = await wait_target_route(tid, 3.0)
            result["route_connected"] = ready
            result["route_kind"] = kind
            result["via"] = via
        resp = connection.respond(HTTPStatus.OK, json.dumps(result))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        return resp
    if u.path == "/api/add":
        q = parse_qs(u.query)
        name = (q.get("name") or [""])[0].strip()
        ip = (q.get("ip") or [""])[0].strip()
        port_s = (q.get("port") or ["8443"])[0].strip()
        ok = False
        try:
            ipaddress.ip_address(ip)
            port = int(port_s)
            ok = 1 <= port <= 65535 and bool(name)
        except Exception:
            ok = False
        if ok:
            tid = "%s:%d" % (ip, port)
            old = NET["peers"].get(tid, {})
            NET["peers"][tid] = {"id": tid, "name": name, "ip": ip, "port": port,
                                 "static": True, "online": old.get("online", False),
                                 "live": old.get("live", False),
                                 "seen": datetime.datetime.now().timestamp()}
            save_static_peers()
            print("[添加] 手动添加电脑:", name, tid)
        resp = connection.respond(HTTPStatus.OK, json.dumps({"ok": ok}))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        return resp
    if u.path == "/api/version":
        pb = (MANIFEST_CACHE or {}).get("page_build") or BUILD
        resp = connection.respond(HTTPStatus.OK, json.dumps({"version": VERSION, "page_build": pb, "central": bool(CENTRAL)}))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/api/route":
        routes = LINK["active"]["route"] if LINK["active"] else None
        resp = connection.respond(HTTPStatus.OK, json.dumps({
            "target": NET["target"] or NET["id"],
            "direct": bool(routes and routes["kind"] == "direct"),
            "connected": LINK["active"] is not None,
            "kind": routes["kind"] if routes else None,
            "via": NET["via"],
            "standby": ({"kind": LINK["standby"]["route"]["kind"],
                         "key": LINK["standby"]["route"]["key"]} if LINK["standby"] else None),
            "routes": [{"key": r["key"], "kind": r["kind"], "via": r.get("via")} for r in LINK["routes"]],
            "switches": LINK["switches"],
            "switch_log": list(LINK["switch_log"]),
            "signal_nodes": [{"id": n.get("id"), "name": n.get("name"), "ip": n.get("ip"), "port": n.get("port")}
                             for n in NET["signal_nodes"].values()]
        }, ensure_ascii=False))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/api/stats":
        resp = connection.respond(HTTPStatus.OK, json.dumps({
            "owner": state.get("owner"), "active": state["active"], "codec": state["codec"],
            "mode": state["mode"], "frames": (PIPE.frames if PIPE else 0),
            "gaps": (PIPE.gaps if PIPE else 0), "drops": (PIPE.drops if PIPE else 0),
            "rx_seq": RXSTAT["seq"], "rx_count": RXSTAT["count"],
            "switches": LINK["switches"]
        }, ensure_ascii=False))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/api/control/restart":
        if request.method != "POST":
            resp = connection.respond(HTTPStatus.METHOD_NOT_ALLOWED,
                                       json.dumps({"ok": False, "error": "POST only"}))
            resp.headers["Content-Type"] = "application/json; charset=utf-8"
            return resp
        if request.headers.get("X-MALIVE-Control", "") != "restart":
            resp = connection.respond(HTTPStatus.FORBIDDEN,
                                      json.dumps({"ok": False, "error": "missing control header"}))
            resp.headers["Content-Type"] = "application/json; charset=utf-8"
            return resp
        if not is_private_control_peer(connection):
            resp = connection.respond(HTTPStatus.FORBIDDEN,
                                      json.dumps({"ok": False, "error": "public address is not allowed"}))
            resp.headers["Content-Type"] = "application/json; charset=utf-8"
            return resp
        try:
            payload = request_manual_restart("phone-web")
            print("[恢复] 收到手机端手动重启请求", payload.get("id"))
            resp = connection.respond(HTTPStatus.OK, json.dumps({
                "ok": True,
                "accepted": True,
                "restart_request_id": payload["id"],
                "message": "电脑端将在数秒内重启服务",
            }, ensure_ascii=False))
        except Exception as e:
            resp = connection.respond(HTTPStatus.INTERNAL_SERVER_ERROR,
                                       json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        resp.headers["Content-Type"] = "application/json; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/qr.png":
        return http_bytes(qr_png(), "image/png")
    if u.path == "/test_voice.wav":
        return http_bytes((BASE / "test_voice.wav").read_bytes(), "audio/wav")
    if u.path == "/qr":
        resp = connection.respond(HTTPStatus.OK, QR_PAGE.replace("__NAME__", NET["name"]))
        resp.headers["Content-Type"] = "text/html; charset=utf-8"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    if u.path == "/jsqr.js":
        p = BASE / "jsqr.js"
        if p.exists():
            return http_bytes(p.read_bytes(), "application/javascript; charset=utf-8")
        return connection.respond(HTTPStatus.NOT_FOUND, "")
    if u.path.startswith("/help/"):
        nm = pathlib.Path(u.path).name
        p = BASE / "help" / nm
        ct = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(p.suffix.lower())
        if ct and p.is_file():
            return http_bytes(p.read_bytes(), ct)
        return connection.respond(HTTPStatus.NOT_FOUND, "")
    if u.path == "/favicon.ico":
        return connection.respond(HTTPStatus.NOT_FOUND, "")
    return None


class BeaconProto(asyncio.DatagramProtocol):
    def datagram_received(self, data, addr):
        try:
            d = json.loads(data.decode("utf-8"))
        except Exception:
            return
        if d.get("id") == NET["id"]:
            return
        old = NET["peers"].get(d["id"])
        if old and old.get("static"):
            old["live"] = d.get("live", False)
            old["online"] = True
            old["seen"] = datetime.datetime.now().timestamp()
            return
        d["seen"] = datetime.datetime.now().timestamp()
        d["online"] = True
        NET["peers"][d["id"]] = d


async def beacon_task():
    loop = asyncio.get_running_loop()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", BEACON_PORT))
    s.setblocking(False)
    await loop.create_datagram_endpoint(BeaconProto, sock=s)
    while True:
        now = datetime.datetime.now().timestamp()
        for k in list(NET["peers"]):
            p = NET["peers"][k]
            if not p.get("static") and now - p.get("seen", 0) > 8:
                del NET["peers"][k]
        msg = json.dumps({"id": NET["id"], "name": NET["name"], "ip": NET["ip"],
                          "port": PORT, "live": state["active"]}).encode("utf-8")
        try:
            s.sendto(msg, ("255.255.255.255", BEACON_PORT))
        except OSError:
            pass
        await asyncio.sleep(2)


async def probe_task():
    """手动添加的电脑：定期 TCP 探活，列表里显示在线/离线"""
    while True:
        for p in list(NET["peers"].values()):
            if not p.get("static"):
                continue
            try:
                r, w = await asyncio.wait_for(
                    asyncio.open_connection(p["ip"], p["port"]), timeout=1.5)
                w.close()
                p["online"] = True
            except Exception:
                p["online"] = False
        await asyncio.sleep(4)


async def main():
    loop = asyncio.get_running_loop()

    def _quiet(l, ctx):
        if isinstance(ctx.get("exception"), (ConnectionResetError, OSError)):
            return
        l.default_exception_handler(ctx)

    loop.set_exception_handler(_quiet)
    try:
        import wincompat
        print(wincompat.log_line())
    except Exception:
        pass
    lan = lan_ip()
    ip = external_ip()
    NET["lan_ip"] = lan
    NET["external_ip"] = ip
    NET["ip"] = ip
    NET["network_mode"] = "external-first"
    NET["id"] = "%s:%d" % (ip, PORT)
    if NAME:
        NET["name"] = NAME
    elif (BASE / "name.txt").exists():
        NET["name"] = (BASE / "name.txt").read_text(encoding="utf-8").strip()
    else:
        NET["name"] = socket.gethostname()
    NET["target"] = NET["id"]
    load_static_peers()
    cert, key = ensure_cert(ip)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    open_audio_stream()
    loop.create_task(audio_supervisor())
    loop.create_task(beacon_task())
    loop.create_task(probe_task())
    loop.create_task(update_task())
    loop.create_task(central_task())
    loop.create_task(central_agent_task())
    async with serve(handler, "0.0.0.0", PORT, ssl=ctx,
                     process_request=process_request, max_size=2 ** 20,
                     ping_interval=20, ping_timeout=20):
        print("=" * 46)
        print("本机名称:", NET["name"], " 手机访问: https://%s:%d" % (ip, PORT))
        print("本机添加二维码: https://%s:%d/qr" % (ip, PORT))
        print("=" * 46)
        await asyncio.Future()


def rotate_runtime_log(path, limit_bytes=2_000_000):
    """启动时轮转 server.log，避免长期运行把系统盘写满。"""
    try:
        p = pathlib.Path(path)
        if p.exists() and p.stat().st_size > limit_bytes:
            archive = p.with_name(p.name + ".1")
            if archive.exists():
                archive.unlink()
            p.replace(archive)
    except Exception:
        pass


def hide_console_window():
    """隐藏本进程附带的控制台黑窗（即使被 python.exe 或计划任务启动），保持服务后台运行。"""
    if not sys.platform.startswith("win") or "--console" in sys.argv:
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)   # SW_HIDE
    except Exception:
        pass


def run():
    global PORT, NAME, NO_UPDATE, CENTRAL
    hide_console_window()
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--port" and i + 1 < len(args):
            PORT = int(args[i + 1])
        if a == "--name" and i + 1 < len(args):
            NAME = args[i + 1]
        if a == "--no-update":
            NO_UPDATE = True
        if a == "--central" and i + 1 < len(args):
            CENTRAL = args[i + 1]
        if a == "--test-route" and i + 1 < len(args):
            LINK["force"] = set(x.strip() for x in args[i + 1].split(",") if x.strip())
    log_path = BASE / ("server.log" if PORT == 8443 else "server-%d.log" % PORT)
    rotate_runtime_log(log_path)
    log = open(log_path, "a", encoding="utf-8", buffering=1)
    sys.stdout = log
    sys.stderr = log
    print("==== 服务启动 %s 端口 %d ====" % (
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), PORT))
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("已退出")
    except Exception:
        print("[致命] 服务异常退出，等待看门狗重启：")
        print(traceback.format_exc())
        raise


if __name__ == "__main__":
    run()