# 安装/更新 MALIVE 自愈看门狗，并创建开机自启快捷方式。
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File install_watchdog.ps1
#requires -Version 5.1
$ErrorActionPreference = 'Stop'

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Source = Join-Path $Here 'malive_watchdog.ps1'
$ToolsDir = 'C:\Users\Administrator\tools'
$Target = Join-Path $ToolsDir 'malive_watchdog.ps1'
$Vbs = Join-Path $ToolsDir 'malive_watchdog_hidden.vbs'
$StartupDir = [Environment]::GetFolderPath('Startup')
$Lnk = Join-Path $StartupDir 'MALIVEWatchdog.lnk'
$DoctorSource = Join-Path $Here 'malive_doctor.ps1'
$DoctorTarget = Join-Path $ToolsDir 'malive_doctor.ps1'
$DesktopDir = [Environment]::GetFolderPath('Desktop')
$DoctorLnk = Join-Path $DesktopDir 'MALIVE一键诊断.lnk'

if (-not (Test-Path -LiteralPath $Source)) { throw "缺少看门狗源文件: $Source" }
New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

# 停止旧看门狗；互斥锁也会防止重复运行，这里用于立即加载新版本。
Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
    Where-Object {
        $_.ProcessId -ne $PID -and
        $_.Name -match 'powershell|pwsh' -and
        $_.CommandLine -match 'malive_watchdog\.ps1'
    } |
    ForEach-Object {
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop } catch {}
    }

Copy-Item -LiteralPath $Source -Destination $Target -Force

$vbsContent = @'
' MALIVE watchdog hidden launcher
CreateObject("Wscript.Shell").Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File ""C:\Users\Administrator\tools\malive_watchdog.ps1""", 0, False
'@
Set-Content -LiteralPath $Vbs -Value $vbsContent -Encoding ASCII

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($Lnk)
$shortcut.TargetPath = 'wscript.exe'
$shortcut.Arguments = '"' + $Vbs + '"'
$shortcut.WorkingDirectory = $ToolsDir
$shortcut.Description = 'MALIVE service health watchdog'
$shortcut.Save()

if (Test-Path -LiteralPath $DoctorSource) {
    Copy-Item -LiteralPath $DoctorSource -Destination $DoctorTarget -Force
    $doctorInner = '-NoProfile -ExecutionPolicy Bypass -File C:\Users\Administrator\tools\malive_doctor.ps1 -Repair'
    $doctorShortcut = $shell.CreateShortcut($DoctorLnk)
    $doctorShortcut.TargetPath = 'powershell.exe'
    $doctorShortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -Command `"Start-Process powershell -Verb RunAs -ArgumentList '$doctorInner'`""
    $doctorShortcut.WorkingDirectory = $ToolsDir
    $doctorShortcut.Description = 'MALIVE 一键诊断与安全修复'
    $doctorShortcut.Save()
}

Start-Process -FilePath 'wscript.exe' -ArgumentList "`"$Vbs`"" -WindowStyle Hidden
Start-Sleep -Seconds 3

$heartbeat = Join-Path $ToolsDir 'malive_watchdog_heartbeat.json'
if (Test-Path -LiteralPath $heartbeat) {
    Get-Content -LiteralPath $heartbeat -Raw
} else {
    'watchdog installed; heartbeat will be written after first check'
}
