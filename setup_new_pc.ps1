# MicLink 新电脑一键部署（在本仓库根目录、管理员 PowerShell 中运行）
# 用法: .\setup_new_pc.ps1 [-CentralUrl https://<公网IP>:443]
param([string]$CentralUrl = '')
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$ml = Join-Path $root 'mic-link'

# 1) Python 检查
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { '未检测到 Python：请先装 Python 3.11+（python.org，勾选 Add to PATH），再重跑本脚本'; exit 1 }
$pyexe = $py.Source
$pyw = Join-Path (Split-Path $pyexe) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $pyexe }

# 2) 依赖
& $pyexe -m pip install -r (Join-Path $root 'requirements.txt')

# 3) VB-CABLE 虚拟声卡（已装则跳过）
$cable = & $pyexe -c "import sounddevice as sd; print(any('CABLE Input' in d['name'] for d in sd.query_devices()))"
if ($cable -ne 'True') {
  $tmp = Join-Path $env:TEMP 'vbcable'
  Expand-Archive -LiteralPath (Join-Path $root 'drivers\VBCABLE_Driver_Pack46.zip') -DestinationPath $tmp -Force
  $p = Start-Process -FilePath (Join-Path $tmp 'VBCABLE_Setup_x64.exe') -ArgumentList '-i', '-h' -PassThru
  Wait-Process -Id $p.Id -Timeout 120 -ErrorAction SilentlyContinue
  Start-Sleep 3
  'VB-CABLE 安装完成'
}

# 4) 防火墙
netsh advfirewall firewall add rule name="MicLink" dir=in action=allow protocol=TCP localport=8443 | Out-Null
netsh advfirewall firewall add rule name="MicLink-UDP" dir=in action=allow protocol=UDP localport=8446 | Out-Null

# 5) 开机自启计划任务 + 启动
$act = New-ScheduledTaskAction -Execute $pyw -Argument 'server.py' -WorkingDirectory $ml
$trg = New-ScheduledTaskTrigger -AtLogOn
$set = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
$prin = New-ScheduledTaskPrincipal -UserId $env:USERNAME -RunLevel Highest -LogonType Interactive
Register-ScheduledTask -TaskName 'MicLink' -Action $act -Trigger $trg -Settings $set -Principal $prin -Force | Out-Null
Start-ScheduledTask -TaskName 'MicLink'
Start-Sleep 5

# 6) 自签证书加入本机信任（电脑浏览器不再弹警告；手机仍需首次点继续访问）
if (Test-Path (Join-Path $ml 'cert.pem')) {
  Import-Certificate -FilePath (Join-Path $ml 'cert.pem') -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
}

# 7) 接入总服务器（可选）
if ($CentralUrl) {
  Set-Content -LiteralPath (Join-Path $ml 'central.txt') -Value $CentralUrl -Encoding UTF8
  New-Item -ItemType File -Force -Path (Join-Path $ml 'autoupdate.on') | Out-Null
  Stop-ScheduledTask -TaskName 'MicLink'; Start-Sleep 2; Start-ScheduledTask -TaskName 'MicLink'
  "已接入总服务器: $CentralUrl"
}

# 8) 完成提示
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -like '192.168.*' -or $_.IPAddress -like '10.*' } | Select-Object -First 1).IPAddress
''
"部署完成。手机访问: https://${ip}:8443/ （首次点 高级→继续访问）"
'电脑端 AI 软件里把麦克风选为 CABLE Output（或系统设置→声音→输入→CABLE Output）'