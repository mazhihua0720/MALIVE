#requires -Version 5.1
# Malink Windows 电脑端（接收端）打包脚本 → build_apps\win\dist\Malink\Malink.exe
# 用法：powershell -ExecutionPolicy Bypass -File build_win.ps1 [-Python <python.exe>] [-Out <输出目录>]
# 依赖（pip install）：pyinstaller PySide6-Essentials pillow pystray numpy sounddevice websockets cryptography qrcode imageio-ffmpeg
param(
    [string]$Python = 'C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe',
    [string]$Out = ''
)
$ErrorActionPreference = 'Stop'
$HERE = Split-Path -Parent $MyInvocation.MyCommand.Path
$SRC = (Resolve-Path (Join-Path $HERE '..\..')).Path          # mic-link 源码目录
$Version = '0.0.0'
$versionFile = Join-Path $SRC 'VERSION'
if (Test-Path -LiteralPath $versionFile) {
  $Version = ((Get-Content -LiteralPath $versionFile -TotalCount 1) -replace '\s','')
  if (-not $Version) { $Version = '0.0.0' }
}
if (-not $Out) { $Out = Join-Path (Split-Path -Parent $SRC) 'build_apps\win' }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$Out = (Resolve-Path $Out).Path

$FF = (& $Python -c "import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())").Trim().TrimEnd("`r", "`n")
if (-not (Test-Path $FF)) { Write-Host "找不到 ffmpeg: $FF"; exit 2 }

$argList = @('-m', 'PyInstaller', '--noconfirm', '--clean', '--windowed', '--onedir',
    '--contents-directory', '.', '--name', 'Malink', '--icon', (Join-Path $SRC 'malink.ico'),
    '--distpath', (Join-Path $Out 'dist'), '--workpath', (Join-Path $Out 'build'), '--specpath', $Out,
    '--paths', $SRC,
    '--add-data', ("{0};." -f (Join-Path $SRC 'index.html')),
    '--add-data', ("{0};." -f (Join-Path $SRC 'jsqr.js')),
    '--add-data', ("{0};help" -f (Join-Path $SRC 'help')),
    '--add-data', ("{0};." -f (Join-Path $SRC 'rnnoise.rnnn')),
    '--add-data', ("{0};." -f (Join-Path $SRC 'malink.ico')),
    '--add-data', ("{0};." -f (Join-Path $SRC 'malink.png')),
    '--add-data', ("{0};." -f (Join-Path $SRC 'wincompat.py')),
    '--add-data', ("{0};." -f (Join-Path $SRC 'micpipe.py')),
    '--add-data', ("{0};." -f (Join-Path $SRC 'VERSION')),
    '--add-binary', ("{0};." -f $FF),
    '--hidden-import', 'wincompat', '--hidden-import', 'pystray', '--hidden-import', 'PIL',
    '--hidden-import', 'qrcode', '--collect-submodules', 'websockets',
    (Join-Path $SRC 'malink_tray.py'))
& $Python @argList 2>&1 | Select-Object -Last 6
if ($LASTEXITCODE -ne 0) { Write-Host '打包失败'; exit 3 }

$dist = Join-Path $Out 'dist\Malink'
foreach ($f in 'cert.pem', 'key.pem', 'server.log', 'tray.log', 'pcs.json', 'name.txt') {
    Remove-Item (Join-Path $dist $f) -ErrorAction SilentlyContinue
}
Copy-Item (Join-Path $HERE '使用说明.txt') $dist -Force -ErrorAction SilentlyContinue
$zip = Join-Path (Split-Path -Parent $SRC) ("downloads\apps\MALIVE-Windows-x64-{0}.zip" -f $Version)
New-Item -ItemType Directory -Force -Path (Split-Path $zip) | Out-Null
if (Test-Path $zip) { Remove-Item $zip -Force }
Compress-Archive -Path $dist -DestinationPath $zip -CompressionLevel Optimal
Write-Host ("完成: {0}  ({1:N1} MB)" -f $zip, ((Get-Item $zip).Length / 1MB))