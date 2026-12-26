# -*- coding: utf-8 -*-
"""发布新版本：打包 mic-link → central/pkg/ + 写 central/manifest.json（sha256 校验）。
用法: python make_pkg.py <版本号> [页面构建号]   例: python make_pkg.py 2.1.2 20261224
发布后把 central/ 目录同步到总服务器即完成"一更新、全部自动更新"的下发准备。
"""
import hashlib
import json
import pathlib
import sys
import zipfile

BASE = pathlib.Path(__file__).resolve().parent
CENT = BASE / "central"
EXCLUDE_DIRS = {"__pycache__", "updates", "pkg", "central"}
EXCLUDE_SUFFIX = {".log", ".zip", ".pyc"}
EXCLUDE_NAMES = {"central.txt", "autoupdate.on", "geo.json", "pcs.json", "name.txt",
                 "cert.pem", "key.pem", "VERSION", "apply.json",
                 "test_recorded.wav", "live_test.wav", "live_speech.wav"}


def main():
    ver = sys.argv[1] if len(sys.argv) > 1 else "0.0.0"
    page_build = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    (CENT / "pkg").mkdir(parents=True, exist_ok=True)
    zpath = CENT / "pkg" / ("malink-%s.zip" % ver)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(BASE.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(BASE)
            if any(part in EXCLUDE_DIRS for part in rel.parts):
                continue
            if p.suffix in EXCLUDE_SUFFIX or p.name in EXCLUDE_NAMES:
                continue
            z.write(p, rel.as_posix())
        z.writestr("VERSION", ver + "\n")
    sha = hashlib.sha256(zpath.read_bytes()).hexdigest()
    manifest = {"version": ver, "page_build": page_build, "channel": "stable",
                "url": "/pkg/" + zpath.name, "sha256": sha}
    (CENT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("包:", zpath, zpath.stat().st_size, "B")
    print("sha256:", sha)
    print("manifest:", json.dumps(manifest, ensure_ascii=False))


if __name__ == "__main__":
    main()