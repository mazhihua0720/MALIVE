#!/usr/bin/env bash
# Malink macOS 接收端打包脚本 → Malink.app + Malink-macOS-2.3.0.zip
# 在 Mac 上运行：bash build_mac.sh
# 前置：xcode-select --install（命令行工具）、python3（3.10+，建议 brew install python@3.12）
# 虚拟声卡：先在 Mac 上装 BlackHole 2ch ——  brew install blackhole-2ch
#           然后 AI 软件里麦克风选 "BlackHole 2ch"；Malink 会自动把声音写进 BlackHole。
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
OUT=${OUT:-"$ROOT/../build_apps/macos"}
mkdir -p "$OUT"
PY=${PYTHON:-python3}

echo "[1/4] 安装依赖"
"$PY" -m pip install --quiet -r "$HERE/requirements-macos.txt" pyinstaller

echo "[2/4] 定位 ffmpeg"
FF=$("$PY" -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())")
echo "ffmpeg: $FF"

echo "[3/4] PyInstaller 打包 Malink.app"
"$PY" -m PyInstaller --noconfirm --clean --windowed --onedir --contents-directory . \
  --name Malink --osx-bundle-identifier com.malink.app \
  --distpath "$OUT/dist" --workpath "$OUT/build" --specpath "$OUT" \
  --paths "$ROOT" \
  --add-data "$ROOT/index.html:." --add-data "$ROOT/jsqr.js:." --add-data "$ROOT/help:help" \
  --add-data "$ROOT/rnnoise.rnnn:." --add-data "$ROOT/malink.ico:." --add-data "$ROOT/malink.png:." \
  --add-data "$ROOT/micpipe.py:." --add-data "$ROOT/wincompat.py:." --add-data "$ROOT/VERSION:." \
  --add-binary "$FF:." \
  --hidden-import pystray --hidden-import PIL --hidden-import qrcode --collect-submodules websockets \
  "$ROOT/malink_tray.py"

echo "[4/4] 压缩成 zip（首次打开需右键-打开 或: xattr -dr com.apple.quarantine Malink.app）"
rm -f "$OUT/Malink-macOS-2.3.0.zip"
ditto -c -k --keepParent "$OUT/dist/Malink.app" "$OUT/Malink-macOS-2.3.0.zip"
ls -lh "$OUT/Malink-macOS-2.3.0.zip"
echo "完成: $OUT/Malink-macOS-2.3.0.zip"