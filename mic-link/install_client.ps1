# -*- coding: utf-8 -*-
# 安装 Malink 电脑端托盘客户端：按 Windows 版本细化（Win7 SP1 / 2008R2 / 2012 / 8.1 / Win10 / Win11 / Server2016-2025）
# 桌面快捷方式 + 开机自启（启动文件夹，全版本通用）+ 防火墙放行 8443 + 立即启动
$ErrorActionPreference = 'Continue'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path

# ---- 1. 识别 Windows 版本 ----
$build = 0; $product = ''
try {
  $cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction Stop
  $build = [int]$cv.CurrentBuildNumber
  $product = [string]$cv.ProductName
} catch {}
$isServer = ($product -match 'Server')
$tier = 'unsupported'
if ($build -ge 10240) { $tier = 'modern' } elseif ($build -ge 7601) { $tier = 'legacy' }
$verName = if ($isServer) { "Windows Server (build $build)" } elseif ($build -ge 22000) { "Windows 11 (build $build)" } elseif ($build -ge 10240) { "Windows 10 (build $build)" } elseif ($build -eq 7601) { "Windows 7 SP1 (build $build)" } elseif ($build -ge 7600) { "Windows 8/8.1 (build $build)" } else { "Windows (build $build)" }
Write-Host ("系统识别: " + $verName + "  [适配级别: " + $tier + "]")
if ($tier -eq 'unsupported') { Write-Host '!! 低于 Windows 7 SP1，未适配，安装可能失败'; }

# ---- 2. 找 pythonw.exe ----
$pyw = 'C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\pythonw.exe'
if (-not (Test-Path -LiteralPath $pyw)) {
  $cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
  if ($cmd) { $pyw = $cmd.Source }
  else { Write-Host '找不到 pythonw.exe，无法安装客户端（请先装 Python 3.8/3.10+）'; exit 1 }
}
$pyver = ''
try { $pyver = (& (Join-Path (Split-Path $pyw) 'python.exe') -c "import sys;print('%d.%d'%sys.version_info[:2])" 2>$null) } catch {}
Write-Host ("Python: " + $pyw + " " + $pyver)

# ---- 3. 版本提示 ----
if ($tier -eq 'legacy') {
  Write-Host '提示: Win7/8.1/Server2008R2~2012R2 不支持 Qt6(PySide6)，托盘会自动降级为 pystray；'
  Write-Host '      Python 请用 3.7/3.8 系列（3.9+ 在 Win7 上装不上），Windows 7 需已打 SP1。'
} elseif ($tier -eq 'modern') {
  Write-Host 'Win10/11/Server2016+：使用 PySide6 托盘客户端（右下角金色麦克风图标）。'
  if ($build -ge 22000) { Write-Host 'Win11 提示：托盘图标默认可能收在「^」折叠区，把它拖到任务栏固定即可。' }
}

# ---- 4. 快捷方式（启动文件夹 Win7 起通用） ----
$script = Join-Path $dir 'malink_tray.py'
$icon = Join-Path $dir 'malink.ico'
$ws = New-Object -ComObject WScript.Shell
function New-Lnk([string]$lnkPath) {
  $s = $ws.CreateShortcut($lnkPath)
  $s.TargetPath = $pyw
  $s.Arguments = '"' + $script + '"'
  $s.WorkingDirectory = $dir
  $s.IconLocation = $icon + ',0'
  $s.Description = 'Malink 电脑端客户端 · 点开显示本机二维码'
  $s.Save()
}
$desktop = [Environment]::GetFolderPath('Desktop')
New-Lnk (Join-Path $desktop 'Malink 客户端.lnk')
$startup = [Environment]::GetFolderPath('Startup')
New-Lnk (Join-Path $startup 'Malink 客户端.lnk')
Write-Host '已创建：桌面「Malink 客户端」+ 启动文件夹自启（所有 Windows 版本通用）'

# ---- 5. 防火墙放行 8443（Vista 起同一命令，需要管理员） ----
try {
  $chk = & netsh advfirewall firewall show rule name="Malink" 2>$null | Out-String
  if ($chk -notmatch 'LocalPort') {
    & netsh advfirewall firewall add rule name="Malink" dir=in action=allow protocol=TCP localport=8443 | Out-Null
    Write-Host '防火墙：已放行 TCP 8443'
  } else { Write-Host '防火墙：Malink 规则已存在' }
} catch {
  Write-Host '防火墙：未放行（请用管理员身份运行，或手动执行 netsh advfirewall firewall add rule name="Malink" dir=in action=allow protocol=TCP localport=8443）'
}

# ---- 6. 启动（若已在运行会自动唤醒并弹出二维码窗口） ----
Start-Process -FilePath $pyw -ArgumentList ('"' + $script + '"') -WorkingDirectory $dir
Write-Host '已启动客户端：右下角金色麦芽图标（Win11 在 ^ 里），左键点开显示二维码；手机点 ＋ 扫一下即添加并切换'