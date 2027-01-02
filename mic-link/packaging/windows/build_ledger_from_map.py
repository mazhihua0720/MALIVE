# -*- coding: utf-8 -*-
"""从 docs/MALIVE全链路故障地图.html 的内置 DATA 生成 CSV 整改台账。"""
import csv
import re
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HTML = ROOT / "docs" / "MALIVE全链路故障地图.html"
OUT = ROOT / "docs" / "MALIVE故障整改台账.csv"

text = HTML.read_text(encoding="utf-8")
item_re = re.compile(r'\{id:"(?P<id>[^"]+)"(.*?)\}(?=,\s*\{id:|\n\s*\];)', re.S)

status_cn = {
    "fixed": "已加固/已修复",
    "verify": "待真机验证",
    "partial": "部分覆盖",
    "open": "待补强",
}
verify_map = {
    "phone": "真机安装新版 App，记录失败阶段并回归",
    "vpn": "手机与电脑蒲公英同组在线，验证虚拟 IP 与 8443 TCP/HTTP",
    "windows": "本机诊断脚本 + 外网地址 curl/手机访问验证",
    "server": "重启/杀进程/HTTP 超时演练，检查健康接口与日志",
    "audio": "音频帧、虚拟声卡电平、录音文件和 AI 应用输入联合验证",
    "ai": "对应 AI 软件真机操作，截图/录屏留证",
    "ops": "构建、发布、同步或恢复演练验证",
}
owner_map = {
    "phone": "手机端",
    "vpn": "网络/蒲公英",
    "windows": "Windows 本机",
    "server": "电脑服务端",
    "audio": "音频链路",
    "ai": "AI 适配",
    "ops": "发布与运维",
}

def field(block, name):
    m = re.search(name + r':"((?:\\.|[^"\\])*)"', block)
    if not m:
        return ""
    return json.loads('"' + m.group(1) + '"')

def fixes(block):
    m = re.search(r'fix:\[(.*?)\]', block, re.S)
    if not m:
        return ""
    vals = re.findall(r'"((?:\\.|[^"\\])*)"', m.group(1))
    return "；".join(json.loads('"' + v + '"') for v in vals)

manual_fields = ["处理结果", "验证日期", "证据位置", "备注"]
saved_manual = {}
if OUT.exists():
    try:
        with OUT.open("r", encoding="utf-8-sig", newline="") as f:
            for old in csv.DictReader(f):
                fid = old.get("故障ID")
                if fid:
                    saved_manual[fid] = {k: old.get(k, "") for k in manual_fields}
    except Exception:
        saved_manual = {}

rows = []
for m in item_re.finditer(text):
    block = m.group(0)
    fid = m.group("id")
    layer = field(block, "layer")
    status = field(block, "status")
    title = field(block, "title")
    symptom = field(block, "symptom")
    action = fixes(block)
    if status == "verify":
        priority = "P0" if layer in ("phone", "vpn", "audio") else "P1"
        evidence = "需真机/外网端到端证据；本机接口通过不算完成"
    elif status == "open":
        priority = "P1" if layer in ("phone", "vpn", "server", "audio", "ai") else "P2"
        evidence = verify_map.get(layer, "功能回归")
    elif status == "partial":
        priority = "P1"
        evidence = "补齐异常分支、自动化检查或真机回归"
    else:
        priority = "P2"
        evidence = "保留脚本/日志/演练记录，后续版本回归"
    rows.append({
        "故障ID": fid,
        "链路层": field(block, "layerName"),
        "故障点": title,
        "当前状态": status_cn.get(status, status),
        "优先级": priority,
        "现象": symptom,
        "整改/排查措施": action,
        "验证方式": evidence,
        "责任域": owner_map.get(layer, layer),
        "处理结果": "",
        "验证日期": "",
        "证据位置": "",
        "备注": "",
    })
    if fid in saved_manual:
        rows[-1].update(saved_manual[fid])

with OUT.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)

print(f"generated {OUT} rows={len(rows)}")
