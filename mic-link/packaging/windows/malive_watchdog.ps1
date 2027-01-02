# MALIVE Windows 自愈看门狗
# 职责：
#   1. 同时检查 8443 监听和 /api/tray HTTP 响应，识别“端口还在但事件循环假死”。
#   2. 连续失败后精确停止占用 8443 的旧进程，并重新启动源码版 server.py。
#   3. 限制重启频率，避免端口冲突/代码异常时无限杀进程。
#   4. 检查蒲公英服务、虚拟网卡和 8443 入站防火墙规则；不根据手机是否在线频繁重启蒲公英。
#   5. 写心跳、状态 JSON 和轮转日志，便于远程排查。
# 不处理 GitHub 同步，不读取/上传证书、录音或业务日志。

#requires -Version 5.1
param(
    [switch]$Once
)

$ErrorActionPreference = 'SilentlyContinue'

$MicDir = 'C:\Users\Administrator\Doubao\chats\2026-12-23\new-chat-1\mic-link'
$PythonW = 'C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\pythonw.exe'
$ToolsDir = 'C:\Users\Administrator\tools'
$LogFile = Join-Path $ToolsDir 'malive_watchdog.log'
$HeartbeatFile = Join-Path $ToolsDir 'malive_watchdog_heartbeat.json'
$StateFile = Join-Path $ToolsDir 'malive_watchdog_state.json'
$RestartRequestFile = Join-Path $ToolsDir 'malive_restart_request.json'
$Port = 8443
$CheckIntervalSeconds = 15
$PortFailThreshold = 2
$HttpFailThreshold = 3
$StartWaitSeconds = 35
$RestartCooldownSeconds = 75
$StormWindowMinutes = 15
$StormMaxRestarts = 5
$StormBackoffMinutes = 5
$PgyRepairIntervalMinutes = 5
$FirewallCheckIntervalMinutes = 60

$script:PortFailCount = 0
$script:HttpFailCount = 0
$script:LastRestartAt = [datetime]::MinValue
$script:LastManualRestartAt = [datetime]::MinValue
$script:BackoffUntil = [datetime]::MinValue
$script:LastPgyCheck = [datetime]::MinValue
$script:LastFirewallCheck = [datetime]::MinValue
$script:LastSkipLogAt = [datetime]::MinValue
$script:LastAction = 'started'
$script:RestartTimes = New-Object 'System.Collections.Generic.List[datetime]'

if (-not (Test-Path -LiteralPath $ToolsDir)) {
    New-Item -ItemType Directory -Path $ToolsDir -Force | Out-Null
}

function Write-WatchLog {
    param([string]$Message, [string]$Level = 'INFO')
    try {
        if ((Test-Path -LiteralPath $LogFile) -and ((Get-Item -LiteralPath $LogFile).Length -gt 2MB)) {
            $archive = "$LogFile.1"
            if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive -Force }
            Move-Item -LiteralPath $LogFile -Destination $archive -Force
        }
        $line = '{0} [{1}] {2}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Level, $Message
        Add-Content -LiteralPath $LogFile -Value $line -Encoding UTF8
    } catch {}
}

function Write-WatchState {
    param(
        [bool]$Healthy,
        [bool]$PortOk,
        [bool]$HttpOk,
        [string]$Detail
    )
    try {
        $backoffText = $null
        if ($script:BackoffUntil -gt (Get-Date)) {
            $backoffText = $script:BackoffUntil.ToString('o')
        }
        $state = [ordered]@{
            ts = (Get-Date -Format 'o')
            pid = $PID
            healthy = $Healthy
            port_ok = $PortOk
            http_ok = $HttpOk
            port_fails = $script:PortFailCount
            http_fails = $script:HttpFailCount
            last_action = $script:LastAction
            backoff_until = $backoffText
            detail = $Detail
        }
        $json = $state | ConvertTo-Json -Depth 4
        Set-Content -LiteralPath $HeartbeatFile -Value $json -Encoding UTF8
        Set-Content -LiteralPath $StateFile -Value $json -Encoding UTF8
    } catch {}
}

function Take-ManualRestartRequest {
    try {
        if (-not (Test-Path -LiteralPath $RestartRequestFile)) { return $null }
        $item = Get-Item -LiteralPath $RestartRequestFile -ErrorAction Stop
        if (((Get-Date) - $item.LastWriteTime).TotalMinutes -gt 5) {
            Remove-Item -LiteralPath $RestartRequestFile -Force -ErrorAction SilentlyContinue
            Write-WatchLog 'discarded stale manual restart request'
            return $null
        }
        $raw = Get-Content -LiteralPath $RestartRequestFile -Raw -Encoding UTF8
        Remove-Item -LiteralPath $RestartRequestFile -Force -ErrorAction SilentlyContinue
        $data = $raw | ConvertFrom-Json
        return [pscustomobject]@{
            Id = [string]$data.id
            Source = [string]$data.source
        }
    } catch {
        try { Remove-Item -LiteralPath $RestartRequestFile -Force -ErrorAction SilentlyContinue } catch {}
        Write-WatchLog "manual restart request parse failed: $($_.Exception.Message)" 'WARN'
        return $null
    }
}

function Test-ServerHealth {
    $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    $portOk = $null -ne $listener
    $httpOk = $false
    $body = ''
    $httpCode = ''

    if ($portOk) {
        # --noproxy 防止本机 Clash/系统代理把 127.0.0.1 请求劫持；-k 信任本机自签名证书。
        $raw = & curl.exe --noproxy '*' -k -sS -o - -w "`n%{http_code}" --max-time 5 "https://127.0.0.1:$Port/api/tray" 2>$null
        $text = ($raw -join "`n")
        $parts = $text.TrimEnd().Split("`n")
        if ($parts.Count -gt 0) { $httpCode = $parts[-1].Trim() }
        if ($parts.Count -gt 1) { $body = ($parts[0..($parts.Count - 2)] -join "`n") }
        if ($LASTEXITCODE -eq 0 -and $httpCode -eq '200' -and $body -match '"network_mode"' -and $body -match '"connected"') {
            $httpOk = $true
        }
    }

    $listenerPid = 0
    if ($listener) { $listenerPid = [int]$listener.OwningProcess }

    if (-not $portOk) {
        $detail = "port $Port not listening"
    } elseif (-not $httpOk) {
        $detail = "http health failed, curl=$LASTEXITCODE code=$httpCode"
    } else {
        $detail = 'ok'
    }

    return [pscustomobject]@{
        Healthy = ($portOk -and $httpOk)
        PortOk = $portOk
        HttpOk = $httpOk
        ListenerPid = $listenerPid
        Detail = $detail
    }
}

function Get-MalinkServerPids {
    param([int]$ListenerPid = 0)

    $set = New-Object 'System.Collections.Generic.HashSet[int]'
    if ($ListenerPid -gt 0) { [void]$set.Add($ListenerPid) }

    try {
        Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object {
                $_.ProcessId -gt 0 -and
                ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') -and
                $_.CommandLine -and
                ($_.CommandLine -match 'server\.py') -and
                ($_.CommandLine -match [regex]::Escape($MicDir))
            } |
            ForEach-Object { [void]$set.Add([int]$_.ProcessId) }
    } catch {}

    return @($set)
}

function Stop-MalinkServer {
    param([int]$ListenerPid = 0)

    $pids = Get-MalinkServerPids -ListenerPid $ListenerPid
    foreach ($processId in $pids) {
        try {
            $p = Get-Process -Id $processId -ErrorAction Stop
            Write-WatchLog "stopping stuck MALIVE server PID=$processId name=$($p.ProcessName)" 'WARN'
            Stop-Process -Id $processId -Force -ErrorAction Stop
        } catch {
            Write-WatchLog "stop PID=$processId failed: $($_.Exception.Message)" 'WARN'
        }
    }

    if ($pids.Count -gt 0) { Start-Sleep -Seconds 3 }

    # 兜底：若仍有进程占用端口，按端口精确停止，避免误杀其他 Python 程序。
    try {
        $remaining = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        foreach ($conn in $remaining) {
            $owner = [int]$conn.OwningProcess
            if ($owner -gt 0) {
                Write-WatchLog "force stopping remaining port owner PID=$owner" 'WARN'
                Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
            }
        }
        if ($remaining) { Start-Sleep -Seconds 2 }
    } catch {}
}

function Start-MalinkServer {
    if (-not (Test-Path -LiteralPath $PythonW)) {
        Write-WatchLog "pythonw not found: $PythonW" 'ERROR'
        return $false
    }
    if (-not (Test-Path -LiteralPath (Join-Path $MicDir 'server.py'))) {
        Write-WatchLog "server.py not found under $MicDir" 'ERROR'
        return $false
    }

    try {
        $env:PYTHONUTF8 = '1'
        $env:PYTHONUNBUFFERED = '1'
        Start-Process -FilePath $PythonW -ArgumentList 'server.py' -WorkingDirectory $MicDir -WindowStyle Hidden
        Write-WatchLog 'server.py start requested'
    } catch {
        Write-WatchLog "start server failed: $($_.Exception.Message)" 'ERROR'
        return $false
    }

    for ($i = 0; $i -lt [math]::Floor($StartWaitSeconds / 3); $i++) {
        Start-Sleep -Seconds 3
        $health = Test-ServerHealth
        if ($health.Healthy) {
            Write-WatchLog "server recovered after approximately $(($i + 1) * 3)s"
            return $true
        }
    }

    Write-WatchLog "server did not pass health check within ${StartWaitSeconds}s" 'ERROR'
    return $false
}

function Update-RestartWindow {
    $now = Get-Date
    $script:RestartTimes.Add($now)
    $cutoff = $now.AddMinutes(-$StormWindowMinutes)
    while ($script:RestartTimes.Count -gt 0 -and $script:RestartTimes[0] -lt $cutoff) {
        $script:RestartTimes.RemoveAt(0)
    }

    $script:LastRestartAt = $now
    if ($script:RestartTimes.Count -ge $StormMaxRestarts) {
        $script:BackoffUntil = $now.AddMinutes($StormBackoffMinutes)
        Write-WatchLog "restart storm detected: $($script:RestartTimes.Count) restarts in ${StormWindowMinutes}m; backing off ${StormBackoffMinutes}m" 'ERROR'
    }
}

function Repair-PgyVpn {
    $now = Get-Date
    if (($now - $script:LastPgyCheck).TotalMinutes -lt $PgyRepairIntervalMinutes) { return }
    $script:LastPgyCheck = $now

    try {
        $service = Get-Service -Name 'PgyVPNEntService' -ErrorAction SilentlyContinue
        if ($null -eq $service) { return }

        if ($service.Status -ne 'Running') {
            Write-WatchLog "PgyVPNEntService status=$($service.Status); starting service" 'WARN'
            Start-Service -Name 'PgyVPNEntService' -ErrorAction Stop
            Start-Sleep -Seconds 10
            $script:LastAction = 'pgy-service-started'
            return
        }

        $adapter = Get-NetAdapter -Name 'OrayBoxVpnEnt' -ErrorAction SilentlyContinue
        if ($adapter -and $adapter.Status -ne 'Up') {
            Write-WatchLog "OrayBoxVpnEnt adapter status=$($adapter.Status); restarting Pgy service" 'WARN'
            Restart-Service -Name 'PgyVPNEntService' -Force -ErrorAction Stop
            Start-Sleep -Seconds 15
            $script:LastAction = 'pgy-adapter-repaired'
        }
    } catch {
        Write-WatchLog "Pgy repair failed: $($_.Exception.Message)" 'WARN'
    }
}

function Ensure-FirewallRule {
    $now = Get-Date
    if (($now - $script:LastFirewallCheck).TotalMinutes -lt $FirewallCheckIntervalMinutes) { return }
    $script:LastFirewallCheck = $now

    try {
        $rule = Get-NetFirewallRule -DisplayName 'MALIVE 8443 自愈规则' -ErrorAction SilentlyContinue |
            Where-Object { $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow' } |
            Select-Object -First 1

        if (-not $rule) {
            New-NetFirewallRule -DisplayName 'MALIVE 8443 自愈规则' `
                -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port `
                -Profile Any -ErrorAction Stop | Out-Null
            Write-WatchLog 'created inbound TCP 8443 firewall rule' 'WARN'
            $script:LastAction = 'firewall-rule-created'
        }
    } catch {
        Write-WatchLog "firewall check failed: $($_.Exception.Message)" 'WARN'
    }
}

function Invoke-OneWatchCycle {
    $now = Get-Date
    $manualRequest = Take-ManualRestartRequest

    if ($manualRequest) {
        if (($now - $script:LastManualRestartAt).TotalSeconds -lt 10) {
            Write-WatchLog "manual restart $($manualRequest.Id) ignored by 10s throttle" 'WARN'
            return
        }

        $health = Test-ServerHealth
        $script:LastManualRestartAt = $now
        Write-WatchLog "manual restart requested id=$($manualRequest.Id) source=$($manualRequest.Source) detail=$($health.Detail)" 'WARN'
        $script:LastAction = 'manual-restarting'
        Write-WatchState -Healthy $false -PortOk $health.PortOk -HttpOk $health.HttpOk -Detail "manual restart: $($health.Detail)"

        Stop-MalinkServer -ListenerPid $health.ListenerPid
        $recovered = Start-MalinkServer
        Update-RestartWindow

        $script:PortFailCount = 0
        $script:HttpFailCount = 0
        $script:BackoffUntil = [datetime]::MinValue
        $script:LastAction = if ($recovered) { 'manual-restart-recovered' } else { 'manual-restart-failed' }
        Write-WatchState -Healthy $recovered -PortOk $recovered -HttpOk $recovered -Detail $(if ($recovered) { 'manual restart recovered' } else { 'manual restart failed' })
        Repair-PgyVpn
        Ensure-FirewallRule
        return
    }

    $health = Test-ServerHealth

    if ($health.Healthy) {
        if ($script:PortFailCount -gt 0 -or $script:HttpFailCount -gt 0) {
            Write-WatchLog 'health recovered'
        }
        $script:PortFailCount = 0
        $script:HttpFailCount = 0
        $script:BackoffUntil = [datetime]::MinValue
        $script:LastAction = 'healthy'
        Write-WatchState -Healthy $true -PortOk $true -HttpOk $true -Detail 'ok'
        Repair-PgyVpn
        Ensure-FirewallRule
        return
    }

    if (-not $health.PortOk) { $script:PortFailCount++ } else { $script:PortFailCount = 0 }
    if (-not $health.HttpOk) { $script:HttpFailCount++ } else { $script:HttpFailCount = 0 }

    $shouldRestart = ($script:PortFailCount -ge $PortFailThreshold) -or
                     ($script:HttpFailCount -ge $HttpFailThreshold)

    $inCooldown = ($now - $script:LastRestartAt).TotalSeconds -lt $RestartCooldownSeconds
    $inBackoff = $script:BackoffUntil -gt $now

    if ($shouldRestart -and -not $inCooldown -and -not $inBackoff) {
        Write-WatchLog "unhealthy: $($health.Detail); portFails=$($script:PortFailCount) httpFails=$($script:HttpFailCount)" 'ERROR'
        $script:LastAction = 'restarting-server'
        Write-WatchState -Healthy $false -PortOk $health.PortOk -HttpOk $health.HttpOk -Detail $health.Detail

        Stop-MalinkServer -ListenerPid $health.ListenerPid
        $recovered = Start-MalinkServer
        Update-RestartWindow

        $script:PortFailCount = 0
        $script:HttpFailCount = 0
        $script:LastAction = if ($recovered) { 'restart-recovered' } else { 'restart-failed' }
    } elseif ($shouldRestart) {
        if (($now - $script:LastSkipLogAt).TotalSeconds -gt 60) {
            $waitReason = if ($inBackoff) { 'restart backoff' } else { 'restart cooldown' }
            Write-WatchLog "failure threshold reached but $waitReason; detail=$($health.Detail)" 'WARN'
            $script:LastSkipLogAt = $now
        }
        $script:LastAction = if ($inBackoff) { 'backoff' } else { 'cooldown' }
    } else {
        $script:LastAction = 'suspect'
    }

    Write-WatchState -Healthy $false -PortOk $health.PortOk -HttpOk $health.HttpOk -Detail $health.Detail
    Repair-PgyVpn
    Ensure-FirewallRule
}

if ($Once) {
    $one = Test-ServerHealth
    $one | ConvertTo-Json -Compress
    if ($one.Healthy) { exit 0 } else { exit 1 }
}

# 单实例运行，避免多个看门狗同时杀进程。
$mutex = New-Object System.Threading.Mutex($false, 'Global\MALIVE_Watchdog_20270102_Health')
if (-not $mutex.WaitOne(0)) { exit 0 }

Write-WatchLog 'health watchdog started (port + HTTP probe + manual restart request)'
try {
    Ensure-FirewallRule
    $lastFullCheck = [datetime]::MinValue
    while ($true) {
        $manualPending = Test-Path -LiteralPath $RestartRequestFile
        $healthDue = ((Get-Date) - $lastFullCheck).TotalSeconds -ge $CheckIntervalSeconds
        if ($manualPending -or $healthDue) {
            try {
                Invoke-OneWatchCycle
            } catch {
                Write-WatchLog "watchdog cycle error: $($_.Exception.Message)" 'ERROR'
                try {
                    Write-WatchState -Healthy $false -PortOk $false -HttpOk $false -Detail "watchdog exception: $($_.Exception.Message)"
                } catch {}
            }
            $lastFullCheck = Get-Date
        }
        Start-Sleep -Seconds 3
    }
} finally {
    try { $mutex.ReleaseMutex() } catch {}
    $mutex.Dispose()
}
