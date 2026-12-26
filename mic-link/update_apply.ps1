# Malink 节点更新执行器（由 server.py 下载校验后 detached 启动）
# 读本目录 apply.json: {dir, bak, task, health, log, version}
# 策略：原地覆盖（不重命名运行目录，避开 Windows 工作目录锁）+ 全量备份回滚
# 健康检查用 curl.exe -k，兼容 Windows PowerShell 5.1 与 pwsh 7
$ErrorActionPreference = 'Stop'
$newdir = Split-Path -Parent $MyInvocation.MyCommand.Path
$cfg = Get-Content (Join-Path $newdir 'apply.json') -Raw | ConvertFrom-Json
function Log($m) { Add-Content -LiteralPath $cfg.log -Value ((Get-Date -Format 's') + ' ' + $m) }
function Kill-Node($port) {
  Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
  Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*server.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Get-Process | Where-Object { $_.ProcessName -like 'ffmpeg*' } |
    ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
}
function Health($url) {
  $code = & curl.exe -k -s -o NUL -w '%{http_code}' --max-time 3 $url 2>$null
  return ($code -eq '200')
}
try {
  Log ('apply start -> ' + $cfg.dir + ' ver ' + $cfg.version)
  $port = ([uri]$cfg.health).Port
  if ($cfg.task) { Stop-ScheduledTask -TaskName $cfg.task -ErrorAction SilentlyContinue }
  Kill-Node $port
  Start-Sleep 2
  if (Test-Path -LiteralPath $cfg.bak) { Remove-Item -LiteralPath $cfg.bak -Recurse -Force }
  Copy-Item -LiteralPath $cfg.dir -Destination $cfg.bak -Recurse -Force
  Log 'backup done'
  Copy-Item -Path (Join-Path $newdir '*') -Destination $cfg.dir -Recurse -Force
  Remove-Item -LiteralPath $newdir -Recurse -Force -ErrorAction SilentlyContinue
  Log 'files applied'
  if ($cfg.task) { Start-ScheduledTask -TaskName $cfg.task }
  Log 'task start issued'
  $ok = $false
  for ($i = 0; $i -lt 45; $i++) {
    Start-Sleep 1
    if ($i -eq 10 -or $i -eq 25) {
      if ($cfg.task) { Start-ScheduledTask -TaskName $cfg.task -ErrorAction SilentlyContinue }
      Log 're-issue task start'
    }
    if (Health $cfg.health) { $ok = $true; break }
  }
  if ($ok) {
    Log 'update ok, health pass'
    Remove-Item -LiteralPath (Join-Path $cfg.dir 'update_failed.json') -Force -ErrorAction SilentlyContinue
  } else {
    Log 'health FAIL -> rollback'
    if ($cfg.task) { Stop-ScheduledTask -TaskName $cfg.task -ErrorAction SilentlyContinue }
    Kill-Node $port
    Start-Sleep 2
    Copy-Item -Path (Join-Path $cfg.bak '*') -Destination $cfg.dir -Recurse -Force
    if ($cfg.task) { Start-ScheduledTask -TaskName $cfg.task }
    Set-Content -LiteralPath (Join-Path $cfg.dir 'update_failed.json') -Value ('{"version":"' + $cfg.version + '"}') -Encoding UTF8
    Log 'rolled back to previous version, marked failed'
  }
} catch {
  Log ('ERR ' + $_.Exception.Message)
}