#!/usr/bin/env python3
"""Malink 总服务器（中央节点）：只跑信令登记册 + 版本更新下发，媒体音频不经过这里。
用法: python3 central.py [--port 443]
需要同目录 cert.pem / key.pem（deploy_central.sh 会自动生成）。
"""
import asyncio
import json
import pathlib
import ssl
import sys
import time
from http import HTTPStatus
from urllib.parse import urlparse, parse_qs

from websockets.asyncio.server import serve
from websockets.asyncio.client import connect as ws_connect

BASE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import admin  # noqa: E402  管理后台 + 收费/授权预留（同进程，独立 HTTPS 端口 /admin）
PORT = 443
ADMIN_PORT = 4443
_args = sys.argv[1:]
for _i, _a in enumerate(_args):
    if _a == "--port":
        PORT = int(_args[_i + 1])
    elif _a == "--admin-port":
        ADMIN_PORT = int(_args[_i + 1])

NODES = {}
CONNS = set()
WS_BY_ID = {}
AGENTS = {}          # 反向常连：节点主动连 /agent?id=<节点id>，跨网/NAT 下主服务器可反向投递兜底音频
STATS = {"signals": 0, "audio_dropped": 0, "relay_sessions": 0, "relay_frames": 0}
SIGNAL_TYPES = ("offer", "answer", "candidate", "route", "probe", "bye", "switch",
                "call", "ring", "accept", "reject", "hangup", "state")


def load_manifest():
    p = BASE / "manifest.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"version": "0.0.0", "page_build": 0, "url": "", "sha256": "", "channel": "stable"}


def http_bytes(body, ctype):
    from websockets.http11 import Response
    from websockets.datastructures import Headers
    h = Headers()
    h["Content-Type"] = ctype
    h["Content-Length"] = str(len(body))
    h["Cache-Control"] = "no-store"
    h["Connection"] = "close"
    return Response(HTTPStatus.OK, HTTPStatus.OK.phrase, h, body)


def json_resp(connection, obj):
    resp = connection.respond(HTTPStatus.OK, json.dumps(obj, ensure_ascii=False))
    resp.headers["Content-Type"] = "application/json; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store"
    return resp


async def process_request(connection, request):
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return None
    u = urlparse(request.path)
    if u.path == "/manifest.json":
        return json_resp(connection, load_manifest())
    if u.path == "/api/version":
        m = load_manifest()
        return json_resp(connection, {"version": m.get("version"), "page_build": m.get("page_build", 0),
                                      "channel": m.get("channel", "stable")})
    if u.path.startswith("/pkg/"):
        name = u.path[len("/pkg/"):]
        root = (BASE / "pkg").resolve()
        p = (root / name).resolve()
        if p.is_file() and str(p).startswith(str(root)):
            return http_bytes(p.read_bytes(), "application/zip")
        return connection.respond(HTTPStatus.NOT_FOUND, "")
    if u.path == "/":
        return json_resp(connection, {"service": "malink-central", "nodes": len(NODES),
                                      "version": load_manifest().get("version"),
                                      "mode": "signaling+update+emergency-relay",
                                      "agents": len(AGENTS), "stats": STATS})
    if u.path == "/api/nodes":
        return json_resp(connection, {"nodes": list(NODES.values()),
                                      "agents": list(AGENTS.keys()), "stats": STATS})
    # 管理后台 /admin、/api/admin/*、/api/license/*、/api/billing/* 由同进程的独立 HTTPS 端口提供
    # （websockets 的握手不支持请求体，POST/支付回调放不下，所以管理后台走 --admin-port，默认 4443）
    return None


async def _pipe(a, b):
    """双向原样透传直到任意一侧结束，立即释放另一侧"""
    async def fwd(src, dst):
        try:
            async for m in src:
                STATS["relay_frames"] += 1
                await dst.send(m)
        except Exception:
            pass
    t1 = asyncio.create_task(fwd(a, b))
    t2 = asyncio.create_task(fwd(b, a))
    done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
    for t in pending:
        t.cancel()


async def agent_handler(ws, aid):
    """节点反向常连通道：主服务器兜底中继时通过它把音频投递给节点"""
    AGENTS[aid] = ws
    admin.log("[agent] 节点上线: " + str(aid))
    try:
        # 不在 handler 里 recv：兜底中继时由 _pipe 独占读取；空闲时也无需读（协议层自动回 pong）
        await ws.wait_closed()
    except Exception:
        pass
    finally:
        if AGENTS.get(aid) is ws:
            AGENTS.pop(aid, None)
            admin.log("[agent] 节点离线: " + str(aid))


async def relay_handler(ws, to):
    """主服务器兜底中继：/relay?to=<节点id> 走节点反向常连；to=<ip:port> 直连该节点"""
    if not to:
        await ws.close()
        return
    STATS["relay_sessions"] += 1
    ok, lic_state = admin.check_relay_allowed(to, NODES)
    if not ok:
        admin.log("[relay] 拒绝兜底中继(授权无效 %s): %s" % (lic_state, to))
        try:
            await ws.send(json.dumps(admin.relay_deny_message(lic_state), ensure_ascii=False))
        except Exception:
            pass
        await ws.close(4403, "license")
        return
    peer = AGENTS.get(to)
    if peer is not None:
        admin.log("[relay] 兜底中继(反向通道): %s → %s" % (ws.remote_address, to))
        await _pipe(ws, peer)
        return
    import re
    if not re.match(r"^\d{1,3}(\.\d{1,3}){3}:\d{1,5}$", to):
        await ws.close()
        return
    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        up = await asyncio.wait_for(ws_connect("wss://%s/relay" % to, ssl=ctx, max_size=2 ** 20,
                                               ping_interval=None), 2.0)
    except Exception as e:
        print("[relay] 主服务器直连目标失败:", to, e)
        await ws.close()
        return
    admin.log("[relay] 兜底中继(直连目标): %s → %s" % (ws.remote_address, to))
    try:
        await _pipe(ws, up)
        await up.close()
    except Exception:
        pass


async def broadcast():
    msg = json.dumps({"type": "nodes", "nodes": list(NODES.values())}, ensure_ascii=False)
    for ws in list(CONNS):
        try:
            await ws.send(msg)
        except Exception:
            pass


async def handler(ws):
    _path = urlparse(getattr(ws.request, "path", "/")).path if hasattr(ws, "request") else "/"
    if _path == "/agent":
        q = parse_qs(urlparse(ws.request.path).query)
        aid = (q.get("id") or ["anon"])[0]
        await agent_handler(ws, aid)
        return
    if _path == "/relay":
        q = parse_qs(urlparse(ws.request.path).query)
        to = (q.get("to") or [None])[0]
        await relay_handler(ws, to)
        return
    CONNS.add(ws)
    nid = None
    try:
        async for raw in ws:
            if isinstance(raw, (bytes, bytearray)):
                STATS["audio_dropped"] += 1     # 总服务器只做信令：媒体帧一律丢弃，不经手音频
                continue
            try:
                d = json.loads(raw)
            except Exception:
                continue
            t = d.get("type")
            if t == "register":
                nid = d.get("id") or "%s:%s" % (ws.remote_address[0], d.get("port", 0))
                NODES[nid] = {"id": nid, "role": d.get("role", "pc"), "name": d.get("name", ""),
                              "ip": d.get("ip") or ws.remote_address[0], "port": d.get("port", 443),
                              "lan": d.get("lan", ""), "version": d.get("version", ""),
                              "did": d.get("did", ""), "seen": time.time()}
                WS_BY_ID[nid] = ws
                try:
                    admin.on_register(nid, NODES[nid], ws.remote_address[0])
                except Exception as e:
                    admin.log("[admin] 登记记录失败: %r" % (e,))
                await ws.send(json.dumps({"type": "registered", "id": nid,
                                          "license": admin.license_status(NODES[nid].get("did", ""))},
                                         ensure_ascii=False))
                await broadcast()
            elif t == "ping":
                if nid and nid in NODES:
                    NODES[nid]["seen"] = time.time()
                await ws.send(json.dumps({"type": "pong", "t": d.get("t")}))
            elif t == "candidates":
                await ws.send(json.dumps({"type": "nodes", "nodes": list(NODES.values())}, ensure_ascii=False))
            elif t in SIGNAL_TYPES and d.get("to"):
                # 纯信令转发：to 可以是单个 id，也可以是 id 列表（多点同时转发）
                to = d.get("to")
                targets = to if isinstance(to, list) else [to]
                delivered, offline = [], []
                for tg in targets:
                    dst = WS_BY_ID.get(tg)
                    if dst is None:
                        offline.append(tg)
                        continue
                    fwd = dict(d)
                    fwd["to"] = tg
                    fwd["from"] = nid
                    try:
                        await dst.send(json.dumps(fwd, ensure_ascii=False))
                        STATS["signals"] += 1
                        delivered.append(tg)
                    except Exception:
                        offline.append(tg)
                if isinstance(to, list):
                    try:
                        await ws.send(json.dumps({"type": "signal_result", "delivered": delivered,
                                                  "offline": offline}, ensure_ascii=False))
                    except Exception:
                        pass
    except Exception:
        pass
    finally:
        CONNS.discard(ws)
        if nid and WS_BY_ID.get(nid) is ws:
            WS_BY_ID.pop(nid, None)
        if nid and nid in NODES:
            NODES.pop(nid, None)
            try:
                await broadcast()
            except Exception:
                pass


async def prune_task():
    while True:
        await asyncio.sleep(15)
        now = time.time()
        dead = [k for k, v in NODES.items() if now - v.get("seen", 0) > 60]
        if dead:
            for k in dead:
                NODES.pop(k, None)
            await broadcast()


def ensure_cert(cert, key):
    """缺少证书时自动生成自签证书（优先 openssl，其次 cryptography），方便本地预览与首次启动"""
    import shutil
    import subprocess
    if shutil.which("openssl"):
        try:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
                            "-keyout", str(key), "-out", str(cert), "-subj", "/CN=Malink Central"],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if cert.exists() and key.exists():
                admin.log("[证书] 已用 openssl 生成自签证书")
                return True
        except Exception:
            pass
    try:
        import datetime
        import ipaddress
        from cryptography import x509
        from cryptography.x509.oid import NameOID
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Malink Central")])
        now = datetime.datetime.now(datetime.timezone.utc)
        c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
             .not_valid_after(now + datetime.timedelta(days=3650))
             .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"),
                            x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
             .sign(k, hashes.SHA256()))
        key.write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                        serialization.NoEncryption()))
        cert.write_bytes(c.public_bytes(serialization.Encoding.PEM))
        admin.log("[证书] 已用 cryptography 生成自签证书")
        return True
    except Exception as e:
        admin.log("[证书] 自动生成失败: %r" % (e,))
        return False


async def main():
    cert, key = BASE / "cert.pem", BASE / "key.pem"
    if not cert.exists() or not key.exists():
        if not ensure_cert(cert, key):
            print("!! 缺少 cert.pem/key.pem，请先运行 deploy_central.sh 生成证书")
            return
    admin.init()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(cert), str(key))
    loop = asyncio.get_running_loop()
    loop.create_task(prune_task())
    # 管理后台：与总服务器同进程、同证书，独立 HTTPS 端口（默认 4443），承载 /admin 与授权/支付接口
    admin_ctx = {"nodes": NODES, "agents": AGENTS, "stats": STATS, "conns": CONNS,
                 "load_manifest": load_manifest}
    try:
        admin.start_http("0.0.0.0", ADMIN_PORT, cert, key, admin_ctx)
    except Exception as e:
        admin.log("!! 管理后台端口 %s 启动失败: %r（信令端口 %s 不受影响）" % (ADMIN_PORT, e, PORT))
    async with serve(handler, "0.0.0.0", PORT, ssl=ctx, process_request=process_request,
                     max_size=2 ** 20, ping_interval=20, ping_timeout=20):
        print("=" * 56)
        admin.log("Malink 总服务器已启动  信令端口: %s  管理后台端口: %s" % (PORT, ADMIN_PORT))
        admin.log("管理后台: https://<服务器IP>:%s/admin  默认账号 admin / malink2026（登录后请改密码）" % ADMIN_PORT)
        admin.log("清单: /manifest.json  版本: /api/version  安装包: /pkg/<name>")
        admin.log("收费开关: %s" % ("已开启(按年授权)" if admin.STORE["settings"]["billing"].get("enabled") else "关闭(免费期，全放行)"))
        print("=" * 56)
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())