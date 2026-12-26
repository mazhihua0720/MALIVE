# -*- coding: utf-8 -*-
"""Malink 管理后台 + 收费/授权预留系统（与总服务器 central.py 同进程、同端口、同证书）。

访问方式：
    管理后台页面   https://<服务器IP>/admin        默认账号 admin / malink2026（登录后请在「系统设置」改密码）
    客户端授权接口 https://<服务器IP>/api/license/status?did=<设备号>

收费设计（核心点）：
    · 现在 billing.enabled = False → 免费期：所有设备一律放行，前端 /api/license/status 返回 status=free，
      且 billing_enabled=False，手机端/电脑端前端据此【不显示任何收费相关内容】，只默默记录设备增长。
    · 以后要收费时：管理后台「系统设置」把「收费校验开关」打开即可，无需改代码：
        - 授权按【电脑（接收端设备）· 年付】计：一台电脑一个授权，手机端不限数量接入；
        - 设备用稳定设备号 did（首次启动生成并保存，跨网络不变）识别；
        - 到期/未授权设备，总服务器兜底中继与登记会被拒绝（/relay 关闭码 4403），节点登记回执带 license 提示；
    · 预留的支付接口（后期接微信/支付宝/收款码时对接）：
        POST /api/billing/order    下单（返回订单号 + 支付占位信息，provider=none 时无真实支付链接）
        POST /api/billing/webhook  支付平台回调（X-Malink-Sign: hex(HMAC-SHA256(webhook_secret, body))）
        GET  /api/billing/plans    年费套餐列表（前端未来展示价格用）
        POST /api/license/activate 激活码/授权码激活（后台可批量生成）
    管理后台可手动「确认收款」把待支付订单变成已支付并自动发放一年授权，用于现在就把流程跑通。
"""
import base64
import collections
import hashlib
import hmac
import json
import math
import os
import pathlib
import secrets
import ssl as _ssl_mod
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

BASE = pathlib.Path(__file__).resolve().parent
STORE_PATH = BASE / "admin_store.json"
LOCK = threading.RLock()
STORE = None
SESSIONS = {}                      # token -> 过期时间戳
RING = collections.deque(maxlen=600)
DEFAULT_USER = "admin"
DEFAULT_PASS = "malink2026"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def log(msg):
    line = time.strftime("%H:%M:%S ") + str(msg)
    RING.append(line)
    print(msg)


# ---------------------------------------------------------------- 存储
def _default_store():
    return {
        "admin": {"user": DEFAULT_USER, "salt": "", "hash": "", "updated_at": 0},
        "settings": {
            "site_name": "Malink",
            "billing": {
                "enabled": False,
                "provider": "none",
                "currency": "CNY",
                "trial_days": 0,
                "default_plan": "annual",
                "webhook_secret": secrets.token_hex(24),
                "pay_url": "",
                "notice": "当前为免费期，全部功能免费开放",
            },
        },
        "plans": [
            {"id": "free", "name": "免费版", "price": 0, "days": 0, "desc": "免费期使用，不售卖", "active": False},
            {"id": "annual", "name": "标准版 · 年付", "price": 99, "days": 365,
             "desc": "按电脑授权，一年有效；手机端不限数量接入", "active": True},
        ],
        "licenses": {},
        "codes": [],
        "orders": [],
        "nodes": {},
    }


def _hash_pw(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), bytes.fromhex(salt), 120000).hex()


def init():
    global STORE
    with LOCK:
        if STORE is not None:
            return STORE
        st = None
        if STORE_PATH.exists():
            try:
                st = json.loads(STORE_PATH.read_text(encoding="utf-8"))
            except Exception:
                st = None
        if not isinstance(st, dict):
            st = _default_store()
        d = _default_store()
        for k, v in d.items():
            st.setdefault(k, v)
        for k, v in d["settings"].items():
            st["settings"].setdefault(k, v)
        for k, v in d["settings"]["billing"].items():
            st["settings"]["billing"].setdefault(k, v)
        st["admin"].setdefault("user", DEFAULT_USER)
        if not st["admin"].get("hash"):
            salt = secrets.token_hex(16)
            st["admin"]["salt"] = salt
            st["admin"]["hash"] = _hash_pw(DEFAULT_PASS, salt)
            st["admin"]["updated_at"] = time.time()
        if not st["settings"]["billing"].get("webhook_secret"):
            st["settings"]["billing"]["webhook_secret"] = secrets.token_hex(24)
        STORE = st
        _write()
        return STORE


def _write():
    if STORE is None:
        return
    tmp = STORE_PATH.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(STORE, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(str(tmp), str(STORE_PATH))
    except Exception as e:
        print("[admin] 保存失败:", e)


def _save():
    with LOCK:
        _write()


# ---------------------------------------------------------------- 业务：套餐 / 授权 / 激活码 / 订单
def find_plan(pid):
    for p in STORE["plans"]:
        if p.get("id") == pid:
            return p
    return None


def license_status(did):
    init()
    b = STORE["settings"]["billing"]
    now = time.time()
    if not b.get("enabled"):
        return {"billing_enabled": False, "did": did, "status": "free", "plan_id": "free",
                "plan_name": "免费期", "expire_at": None, "days_left": None,
                "message": b.get("notice") or "免费期，全部功能免费开放"}
    lic = STORE["licenses"].get(did)
    if not lic:
        return {"billing_enabled": True, "did": did, "status": "unlicensed", "plan_id": "",
                "plan_name": "", "expire_at": None, "days_left": 0,
                "message": "未授权：请购买年费套餐后激活"}
    exp = lic.get("expire_at") or 0
    left = max(0, int(math.ceil((exp - now) / 86400.0)))
    if lic.get("status") == "disabled":
        st, msg = "disabled", "授权已停用，请联系管理员"
    elif exp <= now:
        st, msg = "expired", "授权已到期，请续费后继续使用"
    else:
        st, msg = "active", "授权有效，剩余 %d 天" % left
    return {"billing_enabled": True, "did": did, "status": st, "plan_id": lic.get("plan_id", ""),
            "plan_name": lic.get("plan_name", ""), "expire_at": exp, "days_left": left, "message": msg}


def grant_license(did, plan_id, days=None, note="", source="manual"):
    init()
    did = (did or "").strip()
    if not did:
        raise ValueError("缺少设备号 did")
    plan = find_plan(plan_id)
    if not plan:
        raise ValueError("套餐不存在: %s" % plan_id)
    if days is None:
        days = int(plan.get("days") or 365)
    days = int(days)
    if days <= 0:
        raise ValueError("授权天数必须大于 0")
    now = time.time()
    with LOCK:
        lic = STORE["licenses"].get(did)
        base_t = now
        if lic and lic.get("status") != "disabled" and (lic.get("expire_at") or 0) > now:
            base_t = lic["expire_at"]
        exp = base_t + days * 86400
        STORE["licenses"][did] = {
            "did": did, "plan_id": plan_id, "plan_name": plan.get("name", plan_id),
            "started_at": (lic or {}).get("started_at", now), "expire_at": exp,
            "status": "active", "note": note or (lic or {}).get("note", ""),
            "source": source, "updated_at": now,
        }
        rec = STORE["nodes"].get(did)
        if rec:
            rec["plan_hint"] = plan.get("name", "")
        _write()
    return STORE["licenses"][did]


def _new_code():
    g = lambda: "".join(secrets.choice(CODE_ALPHABET) for _ in range(4))
    return "ML-" + g() + "-" + g() + "-" + g()


def gen_codes(plan_id, count=1, days=None, note=""):
    init()
    plan = find_plan(plan_id)
    if not plan:
        raise ValueError("套餐不存在: %s" % plan_id)
    count = max(1, min(int(count), 500))
    out = []
    now = time.time()
    with LOCK:
        exist = {c["code"] for c in STORE["codes"]}
        for _ in range(count):
            code = _new_code()
            while code in exist:
                code = _new_code()
            exist.add(code)
            rec = {"code": code, "plan_id": plan_id, "plan_name": plan.get("name", plan_id),
                   "days": int(days) if days else int(plan.get("days") or 365),
                   "note": note, "created_at": now, "used_by": None, "used_at": None, "void": False}
            STORE["codes"].append(rec)
            out.append(rec)
        _write()
    return out


def activate_code(did, code):
    init()
    did = (did or "").strip()
    code = (code or "").strip().upper()
    if not did or not code:
        raise ValueError("缺少设备号或激活码")
    with LOCK:
        rec = None
        for c in STORE["codes"]:
            if c["code"] == code:
                rec = c
                break
        if not rec:
            raise ValueError("激活码不存在")
        if rec.get("void"):
            raise ValueError("激活码已作废")
        if rec.get("used_by") and rec["used_by"] != did:
            raise ValueError("激活码已被其他设备使用")
        if rec.get("used_by") == did:
            return {"ok": True, "already": True, "license": license_status(did)}
        rec["used_by"] = did
        rec["used_at"] = time.time()
        lic = grant_license(did, rec["plan_id"], rec.get("days"), note="激活码 " + code, source="code")
        _write()
    return {"ok": True, "already": False, "license": license_status(did), "license_raw": lic}


def create_order(did, plan_id, channel="manual"):
    init()
    did = (did or "").strip()
    plan = find_plan(plan_id)
    if not did:
        raise ValueError("缺少设备号 did")
    if not plan or plan_id == "free":
        raise ValueError("套餐不存在或不可购买")
    if not plan.get("active"):
        raise ValueError("该套餐当前未启用售卖")
    now = time.time()
    oid = "MO" + time.strftime("%y%m%d%H%M%S", time.localtime(now)) + secrets.token_hex(2).upper()
    order = {"id": oid, "did": did, "plan_id": plan_id, "plan_name": plan.get("name", plan_id),
             "amount": plan.get("price", 0), "days": int(plan.get("days") or 365),
             "currency": STORE["settings"]["billing"].get("currency", "CNY"),
             "status": "pending", "channel": channel, "created_at": now, "paid_at": None}
    with LOCK:
        STORE["orders"].insert(0, order)
        _write()
    b = STORE["settings"]["billing"]
    pay = {"order_id": oid, "amount": order["amount"], "currency": order["currency"],
           "provider": b.get("provider", "none"), "pay_url": "",
           "message": "支付渠道未接入（预留接口）：接入后由支付平台回调 /api/billing/webhook 自动开通"}
    if b.get("pay_url"):
        pay["pay_url"] = b["pay_url"].replace("{order_id}", oid).replace("{amount}", str(order["amount"]))
    return {"ok": True, "order": order, "pay": pay}


def mark_order_paid(order_id, channel="manual", note=""):
    init()
    with LOCK:
        order = None
        for o in STORE["orders"]:
            if o["id"] == order_id:
                order = o
                break
        if not order:
            raise ValueError("订单不存在")
        if order["status"] == "paid":
            return {"ok": True, "already": True, "order": order}
        order["status"] = "paid"
        order["paid_at"] = time.time()
        order["channel"] = channel
        if note:
            order["note"] = note
        lic = grant_license(order["did"], order["plan_id"], order.get("days"), note="订单 " + order_id, source=channel)
        _write()
    return {"ok": True, "already": False, "order": order, "license": lic}


# ---------------------------------------------------------------- 节点登记 / 兜底中继校验
def on_register(nid, data, remote_ip=""):
    init()
    did = str(data.get("did") or "").strip()
    now = time.time()
    key = did or ("nid:" + nid)
    with LOCK:
        rec = STORE["nodes"].get(key) or {"did": key, "first_seen": now}
        rec.update({"name": data.get("name") or rec.get("name") or "", "version": data.get("version") or rec.get("version") or "",
                    "ip": data.get("ip") or remote_ip, "port": data.get("port", rec.get("port", 443)),
                    "lan": data.get("lan", ""), "last_seen": now, "last_nid": nid, "has_did": bool(did),
                    "role": data.get("role", rec.get("role", "pc"))})
        STORE["nodes"][key] = rec
        _write()
    return key


def check_relay_allowed(target_id, nodes_live):
    """收费开关打开时：目标电脑授权无效则拒绝总服务器兜底中继。关闭时永远放行。"""
    init()
    if not STORE["settings"]["billing"].get("enabled"):
        return True, ""
    n = nodes_live.get(target_id) or {}
    did = n.get("did") or ""
    if not did:
        return True, ""
    st = license_status(did)
    if st["status"] in ("active", "free"):
        return True, ""
    return False, st["status"]


def relay_deny_message(status):
    return {"type": "license", "status": status,
            "message": "该电脑授权无效(%s)，请在管理后台开通年费授权" % status}


# ---------------------------------------------------------------- HTTP 响应收集 / 路由
class _Out:
    __slots__ = ("status", "body", "ctype")

    def __init__(self):
        self.status = 200
        self.body = b""
        self.ctype = "application/json; charset=utf-8"

    def set(self, status, obj, ctype=None):
        if isinstance(obj, (dict, list)):
            self.body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.ctype = ctype or "application/json; charset=utf-8"
        elif isinstance(obj, str):
            self.body = obj.encode("utf-8")
            self.ctype = ctype or "text/plain; charset=utf-8"
        else:
            self.body = bytes(obj or b"")
            self.ctype = ctype or "application/octet-stream"
        self.status = int(status)


class _Req:
    __slots__ = ("method", "headers", "body")

    def __init__(self, method, headers, body):
        self.method = method
        self.headers = headers
        self.body = body


def _respond(connection, body, ctype="application/json; charset=utf-8", status=HTTPStatus.OK):
    connection.set(status, body, ctype)


def _json(connection, obj, status=HTTPStatus.OK):
    connection.set(status, obj)


def _err(connection, msg, status=HTTPStatus.BAD_REQUEST):
    connection.set(status, {"ok": False, "error": msg})


def _body_json(raw):
    if not raw:
        return {}
    try:
        d = json.loads(raw.decode("utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _new_token():
    t = secrets.token_hex(24)
    SESSIONS[t] = time.time() + 12 * 3600
    return t


def _authed(request, qs):
    tok = ""
    ah = request.headers.get("Authorization", "")
    if ah.lower().startswith("bearer "):
        tok = ah[7:].strip()
    if not tok:
        tok = (qs.get("token") or [""])[0]
    exp = SESSIONS.get(tok)
    if not exp or exp < time.time():
        return False
    SESSIONS[tok] = time.time() + 12 * 3600
    return True


def route(method, path, headers, raw_body, ctx):
    """管理后台 HTTP 路由入口（stdlib ThreadingHTTPServer 线程里调用），返回 (status, body, ctype)"""
    out = _Out()
    try:
        u = urlparse(path)
        p = u.path
        if p in ("/", "/admin", "/admin/"):
            out.set(200, ADMIN_HTML, "text/html; charset=utf-8")
            return out.status, out.body, out.ctype
        if p == "/admin/favicon.ico":
            out.set(200, b"", "image/x-icon")
            return out.status, out.body, out.ctype
        req = _Req(method, headers, raw_body or b"")
        if p.startswith("/api/admin/"):
            _handle_admin(out, req, p, u, ctx)
        elif p.startswith("/api/license/") or p.startswith("/api/billing/"):
            _handle_public(out, req, p, u)
        else:
            _err(out, "接口不存在", HTTPStatus.NOT_FOUND)
    except ValueError as e:
        _err(out, str(e))
    except Exception as e:
        log("[admin] 接口异常 %s: %r" % (path, e))
        _err(out, "服务器内部错误: %s" % e, HTTPStatus.INTERNAL_SERVER_ERROR)
    return out.status, out.body, out.ctype


def start_http(host, port, cert, key, ctx):
    """启动管理后台 HTTPS 服务（独立端口、同进程、同证书），返回 ThreadingHTTPServer"""
    init()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "MalinkAdmin/1.0"

        def log_message(self, fmt, *args):
            pass

        def _read(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except Exception:
                n = 0
            return self.rfile.read(n) if n > 0 else b""

        def _go(self, method):
            raw = self._read()
            status, body, ctype = route(method, self.path, self.headers, raw, ctx)
            try:
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if method != "HEAD":
                    self.wfile.write(body)
            except Exception:
                pass

        def do_GET(self):
            self._go("GET")

        def do_HEAD(self):
            self._go("HEAD")

        def do_POST(self):
            self._go("POST")

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    sctx = _ssl_mod.SSLContext(_ssl_mod.PROTOCOL_TLS_SERVER)
    sctx.load_cert_chain(str(cert), str(key))
    srv.socket = sctx.wrap_socket(srv.socket, server_side=True)
    t = threading.Thread(target=srv.serve_forever, name="admin-http", daemon=True)
    t.start()
    return srv


# ---------------------------------------------------------------- 公共/客户端接口
def _handle_public(connection, request, path, u):
    init()
    qs = parse_qs(u.query)
    method = (request.method or "GET").upper()
    body = _body_json(request.body or b"")
    if path == "/api/license/status" and method == "GET":
        did = (qs.get("did") or [""])[0].strip()
        return _json(connection, license_status(did))
    if path == "/api/billing/plans" and method == "GET":
        b = STORE["settings"]["billing"]
        plans = [{"id": p["id"], "name": p["name"], "price": p.get("price", 0), "days": p.get("days", 365),
                  "desc": p.get("desc", "")} for p in STORE["plans"] if p.get("active") and p["id"] != "free"]
        return _json(connection, {"billing_enabled": bool(b.get("enabled")), "currency": b.get("currency", "CNY"),
                                  "plans": plans, "notice": b.get("notice", "")})
    if path == "/api/license/activate" and method == "POST":
        r = activate_code(body.get("did", ""), body.get("code", ""))
        r["license"] = license_status(body.get("did", ""))
        return _json(connection, r)
    if path == "/api/billing/order" and method == "POST":
        return _json(connection, create_order(body.get("did", ""), body.get("plan_id", ""), channel="web"))
    if path == "/api/billing/webhook" and method == "POST":
        b = STORE["settings"]["billing"]
        sec = b.get("webhook_secret") or ""
        raw = request.body or b""
        sign = request.headers.get("X-Malink-Sign", "")
        expect = hmac.new(sec.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        if not sign or not hmac.compare_digest(sign.lower(), expect.lower()):
            return _err(connection, "签名校验失败", HTTPStatus.UNAUTHORIZED)
        d = _body_json(raw)
        ev = d.get("event") or d.get("type") or ""
        oid = d.get("order_id") or d.get("out_trade_no") or ""
        if ev not in ("order.paid", "payment.success", "paid"):
            return _json(connection, {"ok": True, "ignored": True, "event": ev})
        r = mark_order_paid(oid, channel=d.get("channel") or "webhook", note=d.get("trade_no", ""))
        log("[billing] 支付回调入账 订单=%s 设备=%s" % (oid, (r.get("order") or {}).get("did", "")))
        return _json(connection, r)
    return _err(connection, "接口不存在", HTTPStatus.NOT_FOUND)


# ---------------------------------------------------------------- 管理后台接口
def _handle_admin(connection, request, path, u, ctx):
    init()
    qs = parse_qs(u.query)
    method = (request.method or "GET").upper()
    body = _body_json(request.body or b"")
    sub = path[len("/api/admin/"):].rstrip("/")

    if sub == "login" and method == "POST":
        user = str(body.get("user") or "").strip()
        pw = str(body.get("pass") or "")
        a = STORE["admin"]
        ok = (user == a.get("user")) and hmac.compare_digest(_hash_pw(pw, a["salt"]), a.get("hash", ""))
        if not ok:
            time.sleep(0.4)
            log("[admin] 登录失败 user=%s" % user)
            return _err(connection, "账号或密码错误", HTTPStatus.UNAUTHORIZED)
        tok = _new_token()
        log("[admin] 管理员登录 %s" % user)
        return _json(connection, {"ok": True, "token": tok, "user": user, "must_change": pw == DEFAULT_PASS})

    if sub == "logout" and method == "POST":
        ah = request.headers.get("Authorization", "")
        if ah.lower().startswith("bearer "):
            SESSIONS.pop(ah[7:].strip(), None)
        return _json(connection, {"ok": True})

    if sub == "license-status" and method == "GET":
        # 供节点/客户端查询（不登录）
        return _json(connection, license_status((qs.get("did") or [""])[0].strip()))

    if not _authed(request, qs):
        return _err(connection, "未登录或登录已过期", HTTPStatus.UNAUTHORIZED)

    if sub == "overview":
        return _json(connection, _overview(ctx))
    if sub == "nodes":
        if method == "GET":
            return _json(connection, {"nodes": _nodes_view(ctx)})
        if method == "POST":
            did = str(body.get("did") or "").strip()
            rec = STORE["nodes"].get(did)
            if not rec:
                raise ValueError("设备不存在: %s" % did)
            if "note" in body:
                rec["note"] = str(body.get("note") or "")[:200]
            if "name" in body and str(body.get("name") or "").strip():
                rec["custom_name"] = str(body.get("name")).strip()[:60]
            _save()
            return _json(connection, {"ok": True, "node": _node_row(did, ctx)})
        return _err(connection, "方法不支持", HTTPStatus.METHOD_NOT_ALLOWED)

    if sub == "plans":
        if method == "GET":
            return _json(connection, {"plans": STORE["plans"], "default_plan": STORE["settings"]["billing"]["default_plan"]})
        if method == "POST":
            pid = str(body.get("id") or "").strip().lower()
            if pid:
                p = find_plan(pid)
                if not p:
                    return _err(connection, "套餐不存在")
            else:
                pid = "p" + secrets.token_hex(2)
                p = {"id": pid}
                STORE["plans"].append(p)
            name = str(body.get("name") or p.get("name") or "").strip()
            if not name:
                return _err(connection, "套餐名称不能为空")
            p["name"] = name[:40]
            try:
                p["price"] = float(body.get("price", p.get("price", 0)) or 0)
            except Exception:
                return _err(connection, "价格格式不对")
            try:
                p["days"] = int(body.get("days", p.get("days", 365)) or 365)
            except Exception:
                return _err(connection, "天数格式不对")
            p["desc"] = str(body.get("desc", p.get("desc", "")))[:200]
            if "active" in body:
                p["active"] = bool(body.get("active"))
            _save()
            return _json(connection, {"ok": True, "plan": p})
        return _err(connection, "方法不支持", HTTPStatus.METHOD_NOT_ALLOWED)

    if sub == "plans/delete" and method == "POST":
        pid = str(body.get("id") or "")
        if pid == "free":
            return _err(connection, "免费版不可删除")
        if STORE["settings"]["billing"].get("default_plan") == pid:
            return _err(connection, "该套餐是默认套餐，请先在设置里更换默认套餐")
        STORE["plans"] = [p for p in STORE["plans"] if p["id"] != pid]
        _save()
        return _json(connection, {"ok": True})

    if sub == "licenses":
        if method == "GET":
            return _json(connection, {"licenses": _licenses_view()})
        return _err(connection, "方法不支持", HTTPStatus.METHOD_NOT_ALLOWED)

    if sub == "licenses/grant" and method == "POST":
        did = str(body.get("did") or "").strip()
        plan_id = str(body.get("plan_id") or STORE["settings"]["billing"]["default_plan"])
        days = body.get("days")
        try:
            days = int(days) if str(days or "").strip() else None
        except Exception:
            return _err(connection, "天数格式不对")
        lic = grant_license(did, plan_id, days, note=str(body.get("note") or "后台手动开通"), source="manual")
        # 没有登记过的设备也建档，方便后台显示
        if did not in STORE["nodes"]:
            STORE["nodes"][did] = {"did": did, "first_seen": time.time(), "last_seen": 0, "name": "",
                                   "ip": "", "port": 0, "version": "", "has_did": True, "note": "后台手工登记"}
            _save()
        log("[admin] 手动授权 %s → %s 到期 %s" % (did, lic.get("plan_name"), time.strftime("%Y-%m-%d", time.localtime(lic["expire_at"]))))
        return _json(connection, {"ok": True, "license": lic, "status": license_status(did)})

    if sub == "licenses/revoke" and method == "POST":
        did = str(body.get("did") or "").strip()
        lic = STORE["licenses"].get(did)
        if not lic:
            return _err(connection, "该设备没有授权 record")
        action = str(body.get("action") or "disable")
        if action == "delete":
            STORE["licenses"].pop(did, None)
        else:
            lic["status"] = "disabled" if action == "disable" else "active"
            lic["updated_at"] = time.time()
        _save()
        log("[admin] 授权变更 %s → %s" % (did, action))
        return _json(connection, {"ok": True, "status": license_status(did)})

    if sub == "codes":
        if method == "GET":
            return _json(connection, {"codes": list(reversed(STORE["codes"]))[:500]})
        if method == "POST":
            plan_id = str(body.get("plan_id") or STORE["settings"]["billing"]["default_plan"])
            count = body.get("count", 1)
            days = body.get("days")
            try:
                count = int(count)
                days = int(days) if str(days or "").strip() else None
            except Exception:
                return _err(connection, "数量或天数格式不对")
            out = gen_codes(plan_id, count, days, str(body.get("note") or "")[:80])
            log("[admin] 生成激活码 %d 个 套餐=%s" % (len(out), plan_id))
            return _json(connection, {"ok": True, "codes": out})
        return _err(connection, "方法不支持", HTTPStatus.METHOD_NOT_ALLOWED)

    if sub == "codes/void" and method == "POST":
        code = str(body.get("code") or "").strip().upper()
        for c in STORE["codes"]:
            if c["code"] == code:
                c["void"] = True
                _save()
                return _json(connection, {"ok": True})
        return _err(connection, "激活码不存在")

    if sub == "orders":
        if method == "GET":
            return _json(connection, {"orders": STORE["orders"][:500]})
        return _err(connection, "方法不支持", HTTPStatus.METHOD_NOT_ALLOWED)

    if sub == "orders/create" and method == "POST":
        r = create_order(body.get("did", ""), body.get("plan_id", ""), channel="admin")
        return _json(connection, r)

    if sub == "orders/paid" and method == "POST":
        oid = str(body.get("order_id") or "").strip()
        r = mark_order_paid(oid, channel="manual", note=str(body.get("note") or "后台确认收款"))
        log("[admin] 订单确认收款 %s 金额 %s" % (oid, (r.get("order") or {}).get("amount")))
        return _json(connection, r)

    if sub == "settings":
        if method == "GET":
            s = STORE["settings"]
            return _json(connection, {"site_name": s.get("site_name", "Malink"), "billing": s["billing"],
                                      "admin_user": STORE["admin"].get("user"),
                                      "default_pass_in_use": STORE["admin"].get("hash") == _hash_pw(DEFAULT_PASS, STORE["admin"]["salt"])})
        if method == "POST":
            b = STORE["settings"]["billing"]
            if "enabled" in body:
                b["enabled"] = bool(body.get("enabled"))
            if "provider" in body:
                b["provider"] = str(body.get("provider") or "none")[:30]
            if "currency" in body:
                b["currency"] = str(body.get("currency") or "CNY")[:8]
            if "notice" in body:
                b["notice"] = str(body.get("notice") or "")[:200]
            if "pay_url" in body:
                b["pay_url"] = str(body.get("pay_url") or "")[:300]
            if "default_plan" in body:
                if not find_plan(str(body.get("default_plan"))):
                    return _err(connection, "默认套餐不存在")
                b["default_plan"] = str(body.get("default_plan"))
            if "trial_days" in body:
                try:
                    b["trial_days"] = max(0, int(body.get("trial_days") or 0))
                except Exception:
                    return _err(connection, "试用天数格式不对")
            if body.get("regen_webhook_secret"):
                b["webhook_secret"] = secrets.token_hex(24)
            if body.get("site_name"):
                STORE["settings"]["site_name"] = str(body.get("site_name"))[:40]
            _save()
            log("[admin] 设置已更新：收费开关=%s provider=%s" % ("开" if b.get("enabled") else "关", b.get("provider")))
            return _json(connection, {"ok": True, "billing": b})
        return _err(connection, "方法不支持", HTTPStatus.METHOD_NOT_ALLOWED)

    if sub == "password" and method == "POST":
        old = str(body.get("old") or "")
        new = str(body.get("new") or "")
        a = STORE["admin"]
        if not hmac.compare_digest(_hash_pw(old, a["salt"]), a.get("hash", "")):
            return _err(connection, "原密码不正确")
        if len(new) < 6:
            return _err(connection, "新密码至少 6 位")
        salt = secrets.token_hex(16)
        a["salt"] = salt
        a["hash"] = _hash_pw(new, salt)
        a["updated_at"] = time.time()
        _save()
        SESSIONS.clear()
        log("[admin] 管理员密码已修改")
        return _json(connection, {"ok": True, "relogin": True})

    if sub == "manifest":
        if method == "GET":
            return _json(connection, {"manifest": ctx["load_manifest"](), "pkgs": _pkg_list()})
        if method == "POST":
            m = ctx["load_manifest"]()
            for k in ("version", "channel", "url", "sha256"):
                if k in body:
                    m[k] = str(body.get(k) or "").strip()
            if "page_build" in body:
                try:
                    m["page_build"] = int(body.get("page_build") or 0)
                except Exception:
                    m["page_build"] = m.get("page_build", 0)
            if m.get("url", "").startswith("/pkg/"):
                p = (BASE / "pkg" / m["url"][len("/pkg/"):]).resolve()
                if p.is_file() and (not body.get("sha256") or str(body.get("sha256")).lower() == "auto"):
                    m["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
            try:
                (BASE / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception as e:
                return _err(connection, "写入 manifest 失败: %s" % e)
            log("[admin] 版本清单已更新 version=%s url=%s" % (m.get("version"), m.get("url")))
            return _json(connection, {"ok": True, "manifest": m})
        return _err(connection, "方法不支持", HTTPStatus.METHOD_NOT_ALLOWED)

    if sub == "logs":
        n = 200
        try:
            n = max(10, min(600, int((qs.get("lines") or ["200"])[0])))
        except Exception:
            pass
        return _json(connection, {"logs": list(RING)[-n:]})

    return _err(connection, "接口不存在", HTTPStatus.NOT_FOUND)


def _pkg_list():
    out = []
    d = BASE / "pkg"
    if d.is_dir():
        for p in sorted(d.glob("*"), key=lambda x: x.stat().st_mtime, reverse=True):
            if p.is_file():
                out.append({"name": p.name, "size": p.stat().st_size, "mtime": p.stat().st_mtime})
    return out


def _overview(ctx):
    nodes_live = ctx["nodes"]
    stats = ctx["stats"]
    now = time.time()
    lics = STORE["licenses"]
    active = sum(1 for l in lics.values() if l.get("status") == "active" and (l.get("expire_at") or 0) > now)
    expired = sum(1 for l in lics.values() if (l.get("expire_at") or 0) <= now)
    paid_orders = [o for o in STORE["orders"] if o.get("status") == "paid"]
    ver = {}
    for n in STORE["nodes"].values():
        v = n.get("version") or "-"
        ver[v] = ver.get(v, 0) + 1
    online_dids = set()
    for nid, n in nodes_live.items():
        online_dids.add(n.get("did") or ("nid:" + nid))
    return {
        "ok": True,
        "now": now,
        "billing": STORE["settings"]["billing"],
        "central": {
            "nodes_online": len(nodes_live), "agents_online": len(ctx["agents"]),
            "nodes_known": len(STORE["nodes"]), "signals": stats.get("signals", 0),
            "relay_sessions": stats.get("relay_sessions", 0), "relay_frames": stats.get("relay_frames", 0),
            "audio_dropped": stats.get("audio_dropped", 0),
        },
        "manifest": ctx["load_manifest"](),
        "licenses": {"total": len(lics), "active": active, "expired": expired,
                     "codes_unused": sum(1 for c in STORE["codes"] if not c.get("used_by") and not c.get("void")),
                     "codes_total": len(STORE["codes"])},
        "orders": {"total": len(STORE["orders"]), "paid": len(paid_orders),
                   "revenue": round(sum(o.get("amount", 0) for o in paid_orders), 2)},
        "versions": ver,
        "online_dids": list(online_dids),
        "recent_logs": list(RING)[-10:],
    }


def _node_row(nid_or_did, ctx):
    nodes_live = ctx["nodes"]
    now = time.time()
    did = nid_or_did
    rec = STORE["nodes"].get(did) or {}
    live = None
    live_nid = None
    for nid, n in nodes_live.items():
        if (n.get("did") or ("nid:" + nid)) == did:
            live = n
            live_nid = nid
            break
    st = license_status(did)
    return {
        "did": did,
        "name": rec.get("custom_name") or rec.get("name") or (live or {}).get("name") or "-",
        "note": rec.get("note", ""),
        "online": live is not None,
        "nid": live_nid or rec.get("last_nid") or "",
        "ip": (live or {}).get("ip") or rec.get("ip", ""),
        "port": (live or {}).get("port") or rec.get("port", ""),
        "lan": (live or {}).get("lan") or rec.get("lan", ""),
        "version": (live or {}).get("version") or rec.get("version", ""),
        "role": (live or {}).get("role") or rec.get("role", "pc"),
        "has_did": rec.get("has_did", False),
        "first_seen": rec.get("first_seen", 0),
        "last_seen": (live or {}).get("seen") or rec.get("last_seen", 0),
        "license": st,
    }


def _nodes_view(ctx):
    keys = set(STORE["nodes"].keys())
    for nid, n in ctx["nodes"].items():
        keys.add(n.get("did") or ("nid:" + nid))
    rows = [_node_row(k, ctx) for k in keys]
    rows.sort(key=lambda r: (0 if r["online"] else 1, -(r.get("last_seen") or 0)))
    return rows


def _licenses_view():
    now = time.time()
    rows = []
    for did, l in STORE["licenses"].items():
        rec = STORE["nodes"].get(did) or {}
        left = max(0, int(math.ceil(((l.get("expire_at") or 0) - now) / 86400.0)))
        st = l.get("status", "active")
        if st != "disabled":
            st = "expired" if (l.get("expire_at") or 0) <= now else "active"
        rows.append({"did": did, "name": rec.get("custom_name") or rec.get("name") or "-",
                     "plan_id": l.get("plan_id"), "plan_name": l.get("plan_name"),
                     "started_at": l.get("started_at"), "expire_at": l.get("expire_at"),
                     "days_left": left, "status": st, "note": l.get("note", ""),
                     "source": l.get("source", ""), "updated_at": l.get("updated_at", 0)})
    rows.sort(key=lambda r: -(r.get("updated_at") or 0))
    return rows


# ---------------------------------------------------------------- 管理后台页面（单文件，无外部依赖）
ADMIN_HTML = r"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Malink 管理后台</title>
<style>
:root{--bg:#0a0e13;--panel:#111823;--panel2:#0e141d;--line:#1d2937;--text:#e8eef6;--sub:#8fa0b5;--gold:#e6b45c;--green:#34d399;--red:#f87171;--blue:#60a5fa}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
a{color:var(--gold)}
.login{min-height:100vh;display:flex;align-items:center;justify-content:center;padding:20px;background:radial-gradient(1200px 600px at 20% -10%,#1a2536 0,transparent 60%),radial-gradient(900px 500px at 110% 110%,#2a2113 0,transparent 55%),var(--bg)}
.login .box{width:100%;max-width:380px;background:linear-gradient(180deg,#131b27,#0e141d);border:1px solid var(--line);border-radius:18px;padding:28px 22px;box-shadow:0 24px 60px rgba(0,0,0,.5)}
.logo{display:flex;align-items:center;gap:10px;margin-bottom:4px}
.logo .dot{width:34px;height:34px;border-radius:10px;background:linear-gradient(135deg,var(--gold),#8a5a12);display:flex;align-items:center;justify-content:center;color:#111;font-weight:800;font-size:16px}
.logo b{font-size:20px;letter-spacing:.5px}
.login .tip{color:var(--sub);font-size:12px;margin:6px 0 18px}
input,select,button,textarea{font:inherit;color:inherit}
input,select,textarea{width:100%;background:#0b1119;border:1px solid var(--line);border-radius:10px;padding:10px 12px;outline:none}
input:focus,select:focus,textarea:focus{border-color:var(--gold)}
label{display:block;font-size:12px;color:var(--sub);margin:12px 0 6px}
button{cursor:pointer;background:#172334;border:1px solid var(--line);border-radius:10px;padding:9px 14px;transition:.15s}
button:hover{border-color:#31465e}
button.primary{background:linear-gradient(135deg,#e6b45c,#c98d2b);color:#151008;border:0;font-weight:700}
button.danger{color:#fecaca;border-color:#5b2626;background:#2a1414}
button.ghost{background:transparent}
button.sm{padding:5px 10px;font-size:12px;border-radius:8px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.grow{flex:1}
.layout{display:flex;min-height:100vh}
.side{width:212px;flex:none;background:#0c121a;border-right:1px solid var(--line);padding:18px 12px;position:sticky;top:0;height:100vh;overflow:auto}
.side .logo{padding:0 6px 14px;border-bottom:1px solid var(--line);margin-bottom:12px}
.nav button{display:block;width:100%;text-align:left;background:transparent;border:0;color:var(--sub);padding:10px 12px;border-radius:10px;margin:2px 0;font-size:14px}
.nav button.on{background:#172234;color:var(--gold);font-weight:600}
.nav .sep{height:1px;background:var(--line);margin:10px 4px}
.main{flex:1;min-width:0;padding:18px 20px 60px}
.topbar{display:flex;align-items:center;gap:10px;margin-bottom:16px}
.topbar h1{font-size:19px;margin:0;flex:1}
.chip{display:inline-flex;align-items:center;gap:6px;padding:3px 9px;border-radius:999px;font-size:12px;border:1px solid var(--line);background:#0e151f;color:var(--sub)}
.chip.on{color:#0b1a12;background:var(--green);border:0;font-weight:700}
.chip.warn{color:#2a1c05;background:var(--gold);border:0;font-weight:700}
.chip.off{color:#93a3b8}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:12px}
.card{background:linear-gradient(180deg,#121a26,#0e141d);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.card .k{font-size:12px;color:var(--sub)}
.card .v{font-size:26px;font-weight:750;margin-top:4px;letter-spacing:.3px}
.card .s{font-size:12px;color:var(--sub);margin-top:2px}
.panel{background:linear-gradient(180deg,#121a26,#0e141d);border:1px solid var(--line);border-radius:14px;padding:16px;margin-top:14px}
.panel h2{font-size:15px;margin:0 0 10px}
.banner{border-radius:12px;padding:12px 14px;margin-top:14px;border:1px solid #3b2f1a;background:linear-gradient(90deg,#241b0c,#12130f);color:#f3d49a;font-size:13px}
.banner.on{border-color:#1f4d3a;background:linear-gradient(90deg,#0f2a1f,#0f1617);color:#a7f3d0}
.tbl{width:100%;border-collapse:collapse}
.tbl th{text-align:left;font-size:12px;color:var(--sub);font-weight:600;padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
.tbl td{padding:9px 10px;border-bottom:1px solid #16202c;vertical-align:middle;font-size:13px}
.tbl tr:last-child td{border-bottom:0}
.scroll{overflow:auto;-webkit-overflow-scrolling:touch}
.mono{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px}
.muted{color:var(--sub)}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#556;margin-right:6px}
.dot.g{background:var(--green);box-shadow:0 0 8px rgba(52,211,153,.8)}
.kv{display:grid;grid-template-columns:130px 1fr;gap:6px 12px;font-size:13px}
.kv .k{color:var(--sub)}
pre.logs{background:#080c11;border:1px solid var(--line);border-radius:10px;padding:12px;max-height:60vh;overflow:auto;font:12px/1.55 ui-monospace,SFMono-Regular,Consolas,monospace;color:#a7bacf;white-space:pre-wrap}
.toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%);background:#16212f;border:1px solid #2a3d54;padding:10px 16px;border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,.5);z-index:99;max-width:86vw;font-size:13px}
.toast.err{border-color:#6b2a2a;color:#fecaca}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media(max-width:820px){
 .layout{flex-direction:column}
 .side{width:100%;height:auto;position:static;display:flex;overflow-x:auto;padding:10px}
 .side .logo{border:0;margin:0 10px 0 0;padding:0;white-space:nowrap}
 .nav{display:flex;gap:4px}
 .nav button{white-space:nowrap;width:auto;padding:8px 12px}
 .nav .sep{display:none}
 .main{padding:14px 14px 60px}
 .grid2{grid-template-columns:1fr}
 .hide-sm{display:none}
}
</style></head>
<body>

<div id="loginView" class="login">
  <div class="box">
    <div class="logo"><div class="dot">M</div><b>Malink 管理后台</b></div>
    <div class="tip">总服务器统一管理：节点 · 授权 · 版本 · 日志</div>
    <label>管理员账号</label>
    <input id="lgUser" value="admin" autocomplete="username">
    <label>密码</label>
    <input id="lgPass" type="password" placeholder="默认 malink2026" autocomplete="current-password">
    <div style="height:16px"></div>
    <button class="primary" style="width:100%" onclick="doLogin()">登 录</button>
    <div class="tip" style="margin-top:14px">首次登录后请到「系统设置」修改密码</div>
  </div>
</div>

<div id="appView" class="layout" hidden>
  <aside class="side">
    <div class="logo"><div class="dot">M</div><b>Malink</b></div>
    <div class="nav" id="nav"></div>
  </aside>
  <main class="main">
    <div class="topbar">
      <h1 id="pageTitle">概览</h1>
      <span id="billingChip" class="chip">收费：关</span>
      <button class="sm ghost" onclick="loadTab(curTab)">刷新</button>
      <button class="sm ghost" onclick="doLogout()">退出</button>
    </div>
    <div id="view"></div>
  </main>
</div>

<script>
let TOKEN = localStorage.getItem('malink_admin_token') || '';
let curTab = 'overview';
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s==null?'':s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = (ts) => { if(!ts) return '-'; const d = new Date(ts*1000); const p=(n)=>String(n).padStart(2,'0'); return d.getFullYear()+'-'+p(d.getMonth()+1)+'-'+p(d.getDate())+' '+p(d.getHours())+':'+p(d.getMinutes()); };
const fmtSize = (n) => n>1048576 ? (n/1048576).toFixed(1)+' MB' : (n/1024).toFixed(0)+' KB';

function toast(msg, err){
  const el = document.createElement('div');
  el.className = 'toast' + (err ? ' err' : '');
  el.textContent = msg;
  document.body.appendChild(el);
  setTimeout(()=>el.remove(), 2400);
}

async function api(path, opts){
  opts = opts || {};
  const headers = {};
  if (TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  if (opts.body) headers['Content-Type'] = 'application/json';
  const r = await fetch(path, { method: opts.method || (opts.body ? 'POST' : 'GET'), headers, body: opts.body ? JSON.stringify(opts.body) : undefined });
  let j = {}; try { j = await r.json(); } catch(e) {}
  if (r.status === 401 && path !== '/api/admin/login') { showLogin(); throw new Error(j.error || '请重新登录'); }
  if (!r.ok) throw new Error(j.error || ('请求失败 ' + r.status));
  return j;
}

async function doLogin(){
  const user = $('#lgUser').value.trim(), pass = $('#lgPass').value;
  try {
    const j = await api('/api/admin/login', { body: { user, pass } });
    TOKEN = j.token; localStorage.setItem('malink_admin_token', TOKEN);
    $('#loginView').hidden = true; $('#appView').hidden = false;
    if (j.must_change) toast('当前是默认密码，请到「系统设置」修改');
    buildNav(); loadTab('overview');
  } catch(e){ toast(e.message, true); }
}
async function doLogout(){
  try { await api('/api/admin/logout', { method: 'POST' }); } catch(e){}
  localStorage.removeItem('malink_admin_token'); TOKEN=''; showLogin();
}
function showLogin(){
  $('#loginView').hidden = false; $('#appView').hidden = true; $('#lgPass').value = '';
}

const TABS = [
  ['overview','概览'],['nodes','电脑节点'],['licenses','授权 · 年费'],['plans','套餐价格'],['codes','激活码'],
  ['orders','订单'],['manifest','版本发布'],['settings','系统设置'],['logs','运行日志']
];
let NAV = [];
function buildNav(){
  const planSwitch = { 1:['sep'], 4:['sep'], 6:['sep'] };
  let html = '';
  TABS.forEach((t,i)=>{
    if (planSwitch[i]) html += '<div class="sep"></div>';
    html += '<button data-t="'+t[0]+'" onclick="loadTab(\''+t[0]+'\')">'+t[1]+'</button>';
  });
  $('#nav').innerHTML = html;
  NAV = TABS;
}
function setActive(t){
  $('#nav').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.t === t));
  $('#pageTitle').textContent = (TABS.find(x=>x[0]===t)||['',''])[1];
}

async function loadTab(t){
  curTab = t; setActive(t);
  const box = $('#view'); box.innerHTML = '<div class="panel muted">加载中…</div>';
  try {
    if (t==='overview') await renderOverview(box);
    else if (t==='nodes') await renderNodes(box);
    else if (t==='licenses') await renderLicenses(box);
    else if (t==='plans') await renderPlans(box);
    else if (t==='codes') await renderCodes(box);
    else if (t==='orders') await renderOrders(box);
    else if (t==='manifest') await renderManifest(box);
    else if (t==='settings') await renderSettings(box);
    else if (t==='logs') await renderLogs(box);
  } catch(e){ box.innerHTML = '<div class="panel muted">加载失败：'+esc(e.message)+'</div>'; }
}

function billingChip(b){
  const el = $('#billingChip');
  if (b.enabled) { el.className='chip warn'; el.textContent='收费：已开启（按年授权）'; }
  else { el.className='chip'; el.textContent='收费：关（免费期）'; }
}

async function renderOverview(box){
  const d = await api('/api/admin/overview');
  billingChip(d.billing);
  const c = d.central, l = d.licenses, o = d.orders;
  const cells = [
    ['在线电脑', c.nodes_online, '反向通道 '+c.agents_online+' 台'],
    ['累计登记设备', c.nodes_known, '免费期拉新'],
    ['有效授权', l.active, '已到期 '+l.expired],
    ['激活码未用', l.codes_unused, '共 '+l.codes_total+' 个'],
    ['已收款订单', o.paid, '累计 ¥'+o.revenue],
    ['中继会话', c.relay_sessions, '转发帧 '+c.relay_frames],
    ['信令转发', c.signals, '丢弃媒体帧 '+c.audio_dropped],
    ['当前版本', d.manifest.version||'-', 'page_build '+(d.manifest.page_build||0)],
  ];
  let html = '<div class="banner '+(d.billing.enabled?'on':'')+'">' + (d.billing.enabled
      ? '💰 收费已开启：未授权/到期的电脑，总服务器兜底中继会被拒绝；每年到期需续费。'
      : '🆓 当前免费期：全部功能免费用，客户端前端不显示任何收费入口；后台已记录每台设备，随时可一键开启年费校验。') + '</div>';
  html += '<div class="cards" style="margin-top:14px">' + cells.map(x => '<div class="card"><div class="k">'+x[0]+'</div><div class="v">'+esc(x[1])+'</div><div class="s">'+esc(x[2])+'</div></div>').join('') + '</div>';
  html += '<div class="panel"><h2>版本分布</h2>' + (Object.keys(d.versions).length ? '<div class="row">' + Object.entries(d.versions).map(([k,v])=>'<span class="chip">'+esc(k)+' × '+v+'</span>').join('') + '</div>' : '<div class="muted">暂无登记设备</div>') + '</div>';
  html += '<div class="panel"><h2>最近日志</h2><pre class="logs">' + esc((d.recent_logs||[]).join('\n') || '暂无日志') + '</pre></div>';
  box.innerHTML = html;
}

async function renderNodes(box){
  const d = await api('/api/admin/nodes');
  let html = '<div class="panel"><div class="row" style="margin-bottom:8px"><h2 style="margin:0" class="grow">电脑节点（在线 '+d.nodes.filter(n=>n.online).length+' / 共 '+d.nodes.length+'）</h2></div>';
  if (!d.nodes.length) html += '<div class="muted">还没有电脑注册到总服务器。把各电脑的 central.txt 填成总服务器地址后重启即可自动登记。</div>';
  else {
    html += '<div class="scroll"><table class="tbl"><thead><tr><th>状态</th><th>名称</th><th>设备号 / 地址</th><th>版本</th><th>最近在线</th><th>授权</th><th>操作</th></tr></thead><tbody>';
    d.nodes.forEach(n=>{
      const lic = n.license;
      let badge = '<span class="chip">免费期</span>';
      if (lic.billing_enabled) {
        if (lic.status==='active') badge = '<span class="chip on">有效 · 剩 '+lic.days_left+' 天</span>';
        else if (lic.status==='expired') badge = '<span class="chip" style="color:#fca5a5;border-color:#5b2626">已到期</span>';
        else if (lic.status==='disabled') badge = '<span class="chip">已停用</span>';
        else badge = '<span class="chip" style="color:#fcd34d;border-color:#5c4a1c">未授权</span>';
      }
      html += '<tr>'
        + '<td><span class="dot '+(n.online?'g':'')+'"></span>'+(n.online?'在线':'离线')+'</td>'
        + '<td>'+esc(n.name)+(n.note?'<div class="muted" style="font-size:12px">'+esc(n.note)+'</div>':'')+'</td>'
        + '<td class="mono">'+esc(n.did)+(n.ip?'<div class="muted">'+esc(n.ip)+':'+esc(n.port)+'</div>':'')+'</td>'
        + '<td>'+esc(n.version||'-')+'</td>'
        + '<td class="muted">'+(n.online?'刚刚':fmt(n.last_seen))+'</td>'
        + '<td>'+badge+(lic.billing_enabled&&lic.expire_at?'<div class="muted" style="font-size:12px">至 '+fmt(lic.expire_at)+'</div>':'')+'</td>'
        + '<td><button class="sm" onclick="grantDialog(\''+esc(n.did)+'\')">授权</button> <button class="sm ghost" onclick="editNote(\''+esc(n.did)+'\')">备注</button></td>'
        + '</tr>';
    });
    html += '</tbody></table></div>';
  }
  html += '</div>';
  box.innerHTML = html;
}

async function grantDialog(did){
  const p = await api('/api/admin/plans');
  const opts = p.plans.filter(x=>x.id!=='free').map(x=>x.id+':'+x.name+' ¥'+x.price+'/'+x.days+'天').join('\n');
  const raw = prompt('给设备 '+did+'\n输入 套餐ID（annual=标准版年付），留空=默认套餐：\n'+opts, '');
  if (raw === null) return;
  const plan_id = raw.trim() || '';
  const daysRaw = prompt('授权天数（留空=按套餐天数，365=一年）：', '');
  if (daysRaw === null) return;
  try {
    const body = { did };
    if (plan_id) body.plan_id = plan_id;
    if (daysRaw.trim()) body.days = parseInt(daysRaw, 10);
    const r = await api('/api/admin/licenses/grant', { body });
    toast('已授权，到期：' + fmt(r.license.expire_at));
    loadTab(curTab);
  } catch(e){ toast(e.message, true); }
}
async function editNote(did){
  const v = prompt('设备备注（名称/使用人，便于辨认）：', '');
  if (v === null) return;
  try { await api('/api/admin/nodes', { body: { did, note: v } }); toast('已保存'); loadTab(curTab); } catch(e){ toast(e.message, true); }
}

async function renderLicenses(box){
  const d = await api('/api/admin/licenses');
  let html = '<div class="panel"><div class="row"><h2 class="grow" style="margin:0">年费授权（核心：按电脑授权 · 一年一续）</h2><button class="sm primary" onclick="grantDialog2()">手动开通授权</button></div>'
   + '<div class="muted" style="margin:8px 0 10px;font-size:12px">一台电脑一个授权，手机端不限数量接入。收费开关关闭时下表仅作记录、全部自动放行。</div>';
  if (!d.licenses.length) html += '<div class="muted">暂无授权记录</div>';
  else {
    html += '<div class="scroll"><table class="tbl"><thead><tr><th>设备</th><th>设备号</th><th>套餐</th><th>开始</th><th>到期</th><th>剩余</th><th>状态</th><th>操作</th></tr></thead><tbody>';
    d.licenses.forEach(l=>{
      const st = l.status==='active' ? '<span class="chip on">有效</span>' : l.status==='expired' ? '<span class="chip" style="color:#fca5a5">已到期</span>' : '<span class="chip">已停用</span>';
      html += '<tr><td>'+esc(l.name)+'</td><td class="mono">'+esc(l.did)+'</td><td>'+esc(l.plan_name)+'</td><td class="muted">'+fmt(l.started_at)+'</td><td>'+fmt(l.expire_at)+'</td><td>'+l.days_left+' 天</td><td>'+st+'</td>'
        + '<td><button class="sm" onclick="renewOne(\''+esc(l.did)+'\')">续一年</button> <button class="sm ghost" onclick="toggleLic(\''+esc(l.did)+'\',\''+(l.status==='disabled'?'enable':'disable')+'\')">'+(l.status==='disabled'?'启用':'停用')+'</button></td></tr>';
    });
    html += '</tbody></table></div>';
  }
  html += '</div>';
  box.innerHTML = html;
}
function grantDialog2(){ const did = prompt('输入设备号 did（在「电脑节点」页可复制）：'); if(!did) return; grantDialog(did.trim()); }
async function renewOne(did){ try { const r = await api('/api/admin/licenses/grant', { body: { did, note: '后台续费一年' } }); toast('续费成功，到期 '+fmt(r.license.expire_at)); loadTab(curTab); } catch(e){ toast(e.message, true); } }
async function toggleLic(did, action){ try { await api('/api/admin/licenses/revoke', { body: { did, action } }); toast('已更新'); loadTab(curTab); } catch(e){ toast(e.message, true); } }

async function renderPlans(box){
  const d = await api('/api/admin/plans');
  let html = '<div class="panel"><h2>年费套餐（价格随时可改，现在不售卖）</h2><div class="scroll"><table class="tbl"><thead><tr><th>ID</th><th>名称</th><th>年费价格</th><th>天数</th><th>说明</th><th>售卖</th><th>操作</th></tr></thead><tbody>';
  d.plans.forEach(p=>{
    html += '<tr><td class="mono">'+esc(p.id)+'</td><td>'+esc(p.name)+'</td><td>¥'+p.price+'</td><td>'+p.days+'</td><td class="muted">'+esc(p.desc||'')+'</td><td>'+(p.active?'<span class="chip on">上架</span>':'<span class="chip">停售</span>')+'</td>'
      + '<td><button class="sm" onclick="editPlan(\''+esc(p.id)+'\')">编辑</button>'+(p.id!=='free'?' <button class="sm ghost" onclick="delPlan(\''+esc(p.id)+'\')">删除</button>':'')+'</td></tr>';
  });
  html += '</tbody></table></div><div style="height:10px"></div><button class="sm primary" onclick="editPlan(\'\')">+ 新增套餐</button></div>';
  box.innerHTML = html;
}
async function editPlan(id){
  const d = await api('/api/admin/plans');
  const cur = d.plans.find(p=>p.id===id) || {id:'', name:'', price:99, days:365, desc:'', active:true};
  const name = prompt('套餐名称（如：标准版 · 年付 / 专业版 · 年付）：', cur.name); if (name===null) return;
  const price = prompt('年费价格（元）：', cur.price); if (price===null) return;
  const days = prompt('授权天数（一年=365）：', cur.days); if (days===null) return;
  const desc = prompt('说明（前端展示用）：', cur.desc||''); if (desc===null) return;
  const active = confirm('是否上架售卖？（确定=上架，取消=停售）');
  try {
    const body = { name, price: parseFloat(price), days: parseInt(days,10)||365, desc, active };
    if (id) body.id = id;
    await api('/api/admin/plans', { body }); toast('已保存'); loadTab(curTab);
  } catch(e){ toast(e.message, true); }
}
async function delPlan(id){ if(!confirm('删除套餐 '+id+'？')) return; try { await api('/api/admin/plans/delete', { body: { id } }); toast('已删除'); loadTab(curTab); } catch(e){ toast(e.message, true); } }

async function renderCodes(box){
  const d = await api('/api/admin/codes');
  let html = '<div class="panel"><h2>激活码（预留给收费系统：用户付款后拿到码，在客户端一键激活）</h2>'
   + '<div class="row"><input id="cdCount" type="number" min="1" max="200" value="5" style="width:90px" placeholder="数量">'
   + '<input id="cdNote" class="grow" placeholder="备注（如：首批发售 / 渠道A）">'
   + '<button class="primary sm" onclick="genCodes()">生成激活码</button></div>'
   + '<div class="muted" style="margin:8px 0;font-size:12px">默认按「系统设置」里的默认套餐发码；格式 ML-XXXX-XXXX-XXXX，一码一机，用后自动绑定设备并延长一年。</div>';
  if (!d.codes.length) html += '<div class="muted">还没有生成过激活码</div>';
  else {
    html += '<div class="scroll"><table class="tbl"><thead><tr><th>激活码</th><th>套餐</th><th>天数</th><th>状态</th><th>使用者</th><th>备注</th><th>操作</th></tr></thead><tbody>';
    d.codes.forEach(c=>{
      const st = c.void ? '<span class="chip">作废</span>' : c.used_by ? '<span class="chip on">已用</span>' : '<span class="chip warn">未使用</span>';
      html += '<tr><td class="mono">'+esc(c.code)+'</td><td>'+esc(c.plan_name)+'</td><td>'+c.days+'</td><td>'+st+'</td><td class="mono muted">'+esc(c.used_by||'-')+'</td><td class="muted">'+esc(c.note||'')+'</td>'
        + '<td><button class="sm" onclick="copyText(\''+esc(c.code)+'\')">复制</button>'+(c.void?'':' <button class="sm ghost" onclick="voidCode(\''+esc(c.code)+'\')">作废</button>')+'</td></tr>';
    });
    html += '</tbody></table></div>';
  }
  html += '</div>';
  box.innerHTML = html;
}
function copyText(t){ (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).then(()=>toast('已复制：'+t)).catch(()=>prompt('复制下面激活码：', t)); }
async function genCodes(){ try { const r = await api('/api/admin/codes', { body: { count: parseInt($('#cdCount').value||'1',10), note: $('#cdNote').value } }); toast('已生成 '+r.codes.length+' 个激活码'); loadTab(curTab); } catch(e){ toast(e.message, true); } }
async function voidCode(code){ if(!confirm('作废 '+code+'？')) return; try { await api('/api/admin/codes/void', { body: { code } }); toast('已作废'); loadTab(curTab); } catch(e){ toast(e.message, true); } }

async function renderOrders(box){
  const d = await api('/api/admin/orders');
  let html = '<div class="panel"><h2>订单（预留支付回调 + 手动确认收款）</h2>'
   + '<div class="row"><input id="odDid" class="grow" placeholder="设备号 did"><button class="sm" onclick="createOrder()">为这台设备下单</button></div>';
  if (!d.orders.length) html += '<div class="muted" style="margin-top:10px">暂无订单。接好支付后，客户端下单 → 支付成功回调 /api/billing/webhook → 自动变为已支付并发放一年授权。</div>';
  else {
    html += '<div class="scroll" style="margin-top:10px"><table class="tbl"><thead><tr><th>订单号</th><th>设备号</th><th>套餐</th><th>金额</th><th>状态</th><th>渠道</th><th>创建</th><th>操作</th></tr></thead><tbody>';
    d.orders.forEach(o=>{
      const st = o.status==='paid' ? '<span class="chip on">已支付</span>' : o.status==='cancelled' ? '<span class="chip">已取消</span>' : '<span class="chip warn">待支付</span>';
      html += '<tr><td class="mono">'+esc(o.id)+'</td><td class="mono">'+esc(o.did)+'</td><td>'+esc(o.plan_name)+'</td><td>¥'+o.amount+'</td><td>'+st+'</td><td>'+esc(o.channel||'-')+'</td><td class="muted">'+fmt(o.created_at)+'</td>'
        + '<td>'+(o.status==='pending'?'<button class="sm primary" onclick="markPaid(\''+esc(o.id)+'\')">确认收款</button>':'-')+'</td></tr>';
    });
    html += '</tbody></table></div>';
  }
  html += '</div>';
  box.innerHTML = html;
}
async function createOrder(){
  const did = $('#odDid').value.trim(); if(!did) return toast('请输入设备号', true);
  try { const r = await api('/api/admin/orders/create', { body: { did } }); toast('已创建订单 '+r.order.id); loadTab(curTab); } catch(e){ toast(e.message, true); }
}
async function markPaid(id){ if(!confirm('确认已收到这笔款项？将自动发放一年授权。')) return; try { const r = await api('/api/admin/orders/paid', { body: { order_id: id } }); toast('已确认收款，授权至 '+fmt(r.license.expire_at)); loadTab(curTab); } catch(e){ toast(e.message, true); } }

async function renderManifest(box){
  const d = await api('/api/admin/manifest');
  const m = d.manifest;
  let html = '<div class="panel"><h2>版本更新发布（总服务器 manifest.json）</h2>'
   + '<div class="grid2"><div><label>版本号 version</label><input id="mfVer" value="'+esc(m.version||'')+'"></div>'
   + '<div><label>page_build</label><input id="mfBuild" value="'+esc(m.page_build||0)+'"></div>'
   + '<div><label>包地址 url（如 /pkg/malink-2.4.0.zip）</label><input id="mfUrl" value="'+esc(m.url||'')+'"></div>'
   + '<div><label>sha256（填 auto 自动算）</label><input id="mfSha" value="'+esc(m.sha256||'')+'"></div></div>'
   + '<div style="height:12px"></div><button class="primary" onclick="saveManifest()">保存并发布</button>'
   + '<div class="muted" style="margin-top:8px;font-size:12px">节点每小时检查一次；已装 autoupdate.on 的客户端会自动下载替换。</div></div>'
   + '<div class="panel"><h2>pkg 目录里的安装包</h2>' + (d.pkgs.length ? '<div class="scroll"><table class="tbl"><thead><tr><th>文件名</th><th>大小</th><th>修改时间</th></tr></thead><tbody>' + d.pkgs.map(p=>'<tr><td class="mono">'+esc(p.name)+'</td><td>'+fmtSize(p.size)+'</td><td class="muted">'+fmt(p.mtime)+'</td></tr>').join('') + '</tbody></table></div>' : '<div class="muted">把 zip 放到 central/pkg/ 目录即可出现在这里（也可以在服务器上 scp 上传）</div>') + '</div>';
  box.innerHTML = html;
}
async function saveManifest(){
  try {
    await api('/api/admin/manifest', { body: { version: $('#mfVer').value, page_build: parseInt($('#mfBuild').value||'0',10), url: $('#mfUrl').value, sha256: $('#mfSha').value, channel: 'stable' } });
    toast('已发布'); loadTab(curTab);
  } catch(e){ toast(e.message, true); }
}

async function renderSettings(box){
  const s = await api('/api/admin/settings');
  const b = s.billing;
  const opt = (v,t,cur)=>'<option value="'+v+'" '+(cur===v?'selected':'')+'>'+t+'</option>';
  let html = '<div class="panel"><h2>收费系统开关（核心点：按电脑 · 按年收）</h2>'
   + '<div class="banner '+(b.enabled?'on':'')+'">' + (b.enabled
      ? '收费校验已开启：没授权或到期的电脑，总服务器兜底中继会被拒绝。'
      : '收费校验已关闭（当前免费期）：所有设备畅用，客户端前端不显示任何收费内容。') + '</div>'
   + '<label style="margin-top:14px"><input type="checkbox" id="stEnabled" style="width:auto;margin-right:8px" '+(b.enabled?'checked':'')+'> 开启收费校验（勾上即开始按年费授权放行）</label>'
   + '<div class="grid2"><div><label>支付渠道（预留）</label><select id="stProvider">'+opt('none','未接入（手动确认收款）',b.provider)+opt('wechat','微信支付（待接入）',b.provider)+opt('alipay','支付宝（待接入）',b.provider)+opt('custom','自定义（待接入）',b.provider)+'</select></div>'
   + '<div><label>币种</label><input id="stCurrency" value="'+esc(b.currency||'CNY')+'"></div>'
   + '<div><label>默认套餐 ID（发码/默认授权用）</label><input id="stPlan" value="'+esc(b.default_plan||'annual')+'"></div>'
   + '<div><label>免费试用天数（预留，0=不试用）</label><input id="stTrial" type="number" value="'+esc(b.trial_days||0)+'"></div></div>'
   + '<label>支付链接模板（预留，{order_id}/{amount} 会被替换；留空不显示）</label><input id="stPayurl" value="'+esc(b.pay_url||'')+'" placeholder="如 https://pay.example.com/qr?o={order_id}&a={amount}">'
   + '<label>客户端免费期提示文案</label><input id="stNotice" value="'+esc(b.notice||'')+'">'
   + '<div style="height:14px"></div><button class="primary" onclick="saveSettings()">保存设置</button>'
   + '<div style="margin-top:12px" class="muted">支付回调 Webhook：<span class="mono">POST https://本机/api/billing/webhook</span>，签名头 <span class="mono">X-Malink-Sign = hex(HMAC-SHA256(secret, body))</span></div>'
   + '<div class="row" style="margin-top:8px"><span class="mono grow" style="word-break:break-all">secret: '+esc(b.webhook_secret||'')+'</span><button class="sm ghost" onclick="regenSecret()">重新生成</button></div></div>';
  html += '<div class="panel"><h2>管理员密码</h2>' + (s.default_pass_in_use?'<div class="banner" style="margin-top:0;margin-bottom:10px">⚠️ 正在使用默认密码 malink2026，强烈建议马上修改</div>':'')
   + '<div class="grid2"><div><label>原密码</label><input id="pwOld" type="password"></div><div><label>新密码（至少 6 位）</label><input id="pwNew" type="password"></div></div>'
   + '<div style="height:12px"></div><button onclick="changePw()">修改密码</button></div>';
  box.innerHTML = html;
}
async function saveSettings(){
  try {
    await api('/api/admin/settings', { body: {
      enabled: $('#stEnabled').checked, provider: $('#stProvider').value, currency: $('#stCurrency').value,
      default_plan: $('#stPlan').value, trial_days: parseInt($('#stTrial').value||'0',10),
      pay_url: $('#stPayurl').value, notice: $('#stNotice').value
    }});
    toast('设置已保存'); loadTab(curTab);
    api('/api/admin/overview').then(d=>billingChip(d.billing)).catch(()=>{});
  } catch(e){ toast(e.message, true); }
}
async function regenSecret(){ if(!confirm('重新生成回调密钥？旧的支付回调签名会失效。')) return; try { await api('/api/admin/settings', { body: { regen_webhook_secret: true } }); toast('已重新生成'); loadTab(curTab); } catch(e){ toast(e.message, true); } }
async function changePw(){
  try { await api('/api/admin/password', { body: { old: $('#pwOld').value, new: $('#pwNew').value } }); toast('密码已修改，请重新登录'); localStorage.removeItem('malink_admin_token'); TOKEN=''; showLogin(); } catch(e){ toast(e.message, true); }
}

async function renderLogs(box){
  const d = await api('/api/admin/logs?lines=400');
  box.innerHTML = '<div class="panel"><div class="row" style="margin-bottom:8px"><h2 class="grow" style="margin:0">运行日志（最近 '+d.logs.length+' 条）</h2><button class="sm ghost" onclick="loadTab(\'logs\')">刷新</button></div><pre class="logs" style="margin:0">' + esc((d.logs||[]).join('\n') || '暂无日志') + '</pre></div>';
}

// 启动：有 token 先验证，否则登录
(async function(){
  if (TOKEN) {
    try {
      const d = await api('/api/admin/overview');
      $('#loginView').hidden = true; $('#appView').hidden = false;
      billingChip(d.billing); buildNav(); loadTab('overview');
      return;
    } catch(e){}
  }
  showLogin();
})();
</script>
</body></html>
"""