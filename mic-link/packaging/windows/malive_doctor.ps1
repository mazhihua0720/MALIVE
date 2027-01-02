# MALIVE 一键诊断工具（只读收集；-Repair 只执行安全自愈：防火墙、蒲公英服务、拉起看门狗）
#requires -Version 5.1
param(
    [switch]$Repair,
    [switch]$NoOpen
)

$ErrorActionPreference = 'SilentlyContinue'
$MicDir = 'C:\Users\Administrator\Doubao\chats\2026-12-23\new-chat-1\mic-link'
$ToolsDir = 'C:\Users\Administrator\tools'
$Python = 'C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe'
$Vbs = Join-Path $ToolsDir 'malive_watchdog_hidden.vbs'
$OutDir = 'C:\Users\Administrator\Doubao\chats\2026-12-23\new-chat-1\diagnostics'
$Port = 8443

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$MdPath = Join-Path $OutDir "MALIVE诊断报告_$stamp.md"
$JsonPath = Join-Path $OutDir "MALIVE诊断数据_$stamp.json"

$checks = New-Object System.Collections.Generic.List[object]
$actions = New-Object System.Collections.Generic.List[string]
$recommend = New-Object System.Collections.Generic.List[string]
$logBlocks = [ordered]@{}

function Add-Check {
    param([string]$Id,[string]$Name,[string]$Status,[string]$Detail,[string]$Advice='')
    $checks.Add([pscustomobject]@{id=$Id;name=$Name;status=$Status;detail=$Detail;advice=$Advice}) | Out-Null
    if($Status -eq 'FAIL' -and $Advice){ $recommend.Add("[$Id] $Advice") | Out-Null }
    if($Status -eq 'WARN' -and $Advice){ $recommend.Add("[$Id] $Advice") | Out-Null }
}

function Redact-Text {
    param([string]$Text)
    if($null -eq $Text){ return '' }
    $t = $Text -replace '(?i)(token|access_token|key|private_key|password|passwd|secret|authorization)([=: "]+)[^&\s"''<]+','$1$2***REDACTED***'
    $t = $t -replace 'wss?://[^/\s:@]+:[^/\s@]+@','wss://***:***@'
    return $t
}

function Tail-Redacted {
    param([string]$Path,[int]$Lines=60)
    if(Test-Path -LiteralPath $Path){
        return ((Get-Content -LiteralPath $Path -Tail $Lines -Encoding UTF8 | ForEach-Object { Redact-Text $_ }) -join "`n")
    }
    return '(文件不存在)'
}

function Http-Json {
    param([string]$Url)
    $raw = & curl.exe --noproxy '*' -k -sS --max-time 6 -w "`n%{http_code}" $Url 2>$null
    $text = ($raw -join "`n").TrimEnd()
    $parts = $text.Split("`n")
    $code = if($parts.Count){$parts[-1].Trim()}else{''}
    $body = if($parts.Count -gt 1){($parts[0..($parts.Count-2)] -join "`n")}else{''}
    $json = $null
    try { $json = $body | ConvertFrom-Json } catch {}
    return [pscustomobject]@{Ok=($LASTEXITCODE -eq 0 -and $code -eq '200' -and $null -ne $json);Code=$code;Body=$body;Json=$json}
}

# 1. 系统与路径
$isAdmin = $false
try {
    $id=[Security.Principal.WindowsIdentity]::GetCurrent()
    $isAdmin=(New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
} catch {}
Add-Check 'SYS-ADMIN' '管理员权限' ($(if($isAdmin){'OK'}else{'WARN'})) "IsAdmin=$isAdmin" '修改防火墙/服务可能需要管理员权限；普通诊断不需要。'
Add-Check 'SYS-DIR' 'MALIVE 源码目录' ($(if(Test-Path $MicDir){'OK'}else{'FAIL'})) $MicDir '确认源码目录未被移动或删除。'
$disk = Get-PSDrive C -ErrorAction SilentlyContinue
if($disk){
    $freeGb=[math]::Round($disk.Free/1GB,1)
    Add-Check 'SYS-DISK' 'C 盘剩余空间' ($(if($freeGb -ge 2){'OK'}else{'WARN'})) "${freeGb} GB" '剩余空间过低时清理旧日志、更新包和录音文件。'
}

# 2. 看门狗
$wd = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'malive_watchdog\.ps1' } | Select-Object -First 1
$hbPath = Join-Path $ToolsDir 'malive_watchdog_heartbeat.json'
$hb = $null
if(Test-Path $hbPath){ try{$hb=Get-Content $hbPath -Raw | ConvertFrom-Json}catch{} }
if($wd){
    $hbAge = if($hb){ [int]((Get-Date)-[datetime]$hb.ts).TotalSeconds } else { -1 }
    $st = if($hbAge -ge 0 -and $hbAge -lt 90){'OK'}elseif($hbAge -lt 0){'WARN'}else{'FAIL'}
    Add-Check 'WD-PROC' '自愈看门狗' $st "PID=$($wd.ProcessId), heartbeat_age=${hbAge}s, action=$($hb.last_action)" '心跳过期时重新运行 install_watchdog.ps1。'
}else{
    Add-Check 'WD-PROC' '自愈看门狗' 'FAIL' '未发现 malive_watchdog.ps1 进程' '运行 packaging/windows/install_watchdog.ps1，或使用 -Repair 拉起。'
    if($Repair -and (Test-Path $Vbs)){ Start-Process wscript.exe -ArgumentList "`"$Vbs`""; $actions.Add('已拉起看门狗') | Out-Null }
}

# 3. 端口、进程、HTTP
$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
$listenPid = if($listener){[int]$listener.OwningProcess}else{0}
Add-Check 'NET-LISTEN' "TCP $Port 监听" ($(if($listener){'OK'}else{'FAIL'})) $(if($listener){"PID=$listenPid"}else{'未监听'}) '服务未启动或启动崩溃；查看 server.log，看门狗应自动重启。'

$health = Http-Json "https://127.0.0.1:$Port/api/health"
if($health.Ok){
    $audioOk = [bool]$health.Json.audio_ok
    Add-Check 'HTTP-HEALTH' '本机健康接口' 'OK' "audio_ok=$audioOk clients=$($health.Json.clients) device=$($health.Json.audio_device)" $(if(-not $audioOk){'虚拟声卡打开失败：检查 VB-CABLE 是否安装、是否被独占；服务会自动重试。'}else{''})
}else{
    Add-Check 'HTTP-HEALTH' '本机健康接口' 'FAIL' "curl_exit=$LASTEXITCODE code=$($health.Code) body=$(Redact-Text $health.Body)" '端口存在但 HTTP 无响应属于假死；新版看门狗约 45 秒内会重启。'
}
$tray = Http-Json "https://127.0.0.1:$Port/api/tray"
if($tray.Ok){
    Add-Check 'HTTP-TRAY' '托盘状态接口' 'OK' "connected=$($tray.Json.connected), clients=$($tray.Json.clients), ip=$($tray.Json.ip), audio_ok=$($tray.Json.audio_ok)" ''
}else{
    Add-Check 'HTTP-TRAY' '托盘状态接口' 'WARN' "code=$($tray.Code)" ''
}

if($listenPid -gt 0){
    $p = Get-CimInstance Win32_Process -Filter "ProcessId=$listenPid"
    if($p){ Add-Check 'SVC-PROC' '服务进程命令行' 'OK' (Redact-Text "$($p.Name) $($p.CommandLine)") '' }
}

# 4. 网卡与蒲公英
$pgy = Get-Service PgyVPNEntService -ErrorAction SilentlyContinue
if($pgy){
    $pgyStatus = [string]$pgy.Status
    Add-Check 'PGY-SVC' '蒲公英企业版服务' ($(if($pgyStatus -eq 'Running'){'OK'}else{'FAIL'})) $pgyStatus '启动蒲公英服务；手机和电脑需同账号/同组网。'
    if($Repair -and $pgyStatus -ne 'Running'){
        try{ Start-Service PgyVPNEntService -ErrorAction Stop; $actions.Add('已启动 PgyVPNEntService') | Out-Null }catch{ $actions.Add("启动蒲公英失败：$($_.Exception.Message)") | Out-Null }
    }
}else{
    Add-Check 'PGY-SVC' '蒲公英服务' 'WARN' '未发现 PgyVPNEntService（可能使用个人版或未安装）' '确认实际安装的蒲公英客户端名称。'
}
$pgyAdapter = Get-NetAdapter -Name 'OrayBoxVpnEnt' -ErrorAction SilentlyContinue
$pgyIp = Get-NetIPAddress -InterfaceAlias 'OrayBoxVpnEnt' -AddressFamily IPv4 -ErrorAction SilentlyContinue | Select-Object -First 1
if($pgyAdapter){
    Add-Check 'PGY-NIC' '蒲公英虚拟网卡' ($(if($pgyAdapter.Status -eq 'Up'){'OK'}else{'FAIL'})) "status=$($pgyAdapter.Status), ip=$($pgyIp.IPAddress)" '网卡异常时重启蒲公英服务或电脑。'
}else{
    Add-Check 'PGY-NIC' '蒲公英虚拟网卡' 'WARN' '未发现 OrayBoxVpnEnt' '确认蒲公英已连接并授予 VPN 权限。'
}
$ethIps = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' } | Select-Object -ExpandProperty IPAddress)
Add-Check 'NET-IPS' '本机 IPv4 地址' 'OK' ($ethIps -join ', ') '外网手机不能直达 192.168.*；应使用蒲公英 IP 或公网域名。'

$proxy = netsh winhttp show proxy
$ieProxy = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings' -ErrorAction SilentlyContinue
Add-Check 'NET-PROXY' '系统代理' 'OK' "WinHTTP: $(($proxy | Select-String 'Proxy Server|直接访问') -join '; '); IEProxyEnable=$($ieProxy.ProxyEnable)" '若使用 Clash/TUN，确认蒲公英网段和 127.0.0.1 未被代理劫持。'

# 5. 防火墙
$fw = Get-NetFirewallRule -DisplayName 'MALIVE 8443 自愈规则' -ErrorAction SilentlyContinue | Where-Object {$_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow'} | Select-Object -First 1
if(-not $fw){
    $fw = Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -match 'MALIVE|MicLink' -and $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow' } | Select-Object -First 1
}
if($fw){
    Add-Check 'FW-8443' '8443 入站防火墙' 'OK' $fw.DisplayName ''
}else{
    Add-Check 'FW-8443' '8443 入站防火墙' 'FAIL' '未发现启用的 MALIVE 入站允许规则' '允许 TCP 8443 入站；可运行看门狗安装脚本或 -Repair 自动补规则。'
    if($Repair){
        try{
            New-NetFirewallRule -DisplayName 'MALIVE 8443 自愈规则' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port -Profile Any -ErrorAction Stop | Out-Null
            $actions.Add('已创建 8443 防火墙规则') | Out-Null
        }catch{ $actions.Add("创建防火墙规则失败：$($_.Exception.Message)") | Out-Null }
    }
}

# 6. 音频设备：优先使用正在运行的服务自检结果，避免诊断脚本与服务使用不同音频 API 状态。
if($health.Ok -and $health.Json.audio_ok){
    Add-Check 'AUDIO-CABLE' '虚拟声卡输出设备' 'OK' "服务已打开：$($health.Json.audio_device)" 'AI 软件输入源需选择 CABLE Output；关闭“侦听此设备”避免回音。'
}else{
    $audioDetail = if($health.Ok){ $health.Json.audio_error } else { '健康接口不可用，无法确认音频流' }
    if(Test-Path $Python){
        $code = 'import sounddevice as sd; names=[]
for d in sd.query_devices():
    if d.get("max_output_channels",0)>0:
        n=d.get("name","")
        if any(k.lower() in n.lower() for k in ["CABLE","BlackHole","Loopback","Soundflower","VB-Cable"]):
            names.append(n)
print(" | ".join(names))'
        $audioNames = (& $Python -c $code 2>$null | Out-String).Trim()
        if($audioNames){ $audioDetail += "；系统枚举到：$audioNames" }
    }
    Add-Check 'AUDIO-CABLE' '虚拟声卡输出设备' 'FAIL' $audioDetail '检查 VB-CABLE 安装/禁用/独占；新版服务会自动重试，仍失败时重启电脑。'
}

# 7. 日志摘要
$serverLog = Join-Path $MicDir 'server.log'
$accessLog = Join-Path $MicDir 'access.log'
$wdLog = Join-Path $ToolsDir 'malive_watchdog.log'
$logBlocks['server_tail'] = Tail-Redacted $serverLog 80
$logBlocks['access_tail'] = Tail-Redacted $accessLog 40
$logBlocks['watchdog_tail'] = Tail-Redacted $wdLog 50

$traceHits = @()
$historicalHits = 0
if(Test-Path $serverLog){
    $allLogLines = @(Get-Content -LiteralPath $serverLog -Encoding UTF8)
    $lastStart = -1
    for($i=0; $i -lt $allLogLines.Count; $i++){
        if($allLogLines[$i] -match '==== .*服务启动'){ $lastStart = $i }
    }
    $currentLines = if($lastStart -ge 0){ $allLogLines[$lastStart..($allLogLines.Count-1)] } else { $allLogLines }
    $currentMatches = @($currentLines | Select-String -Pattern 'Traceback|致命|Error|Exception|Failed|失败' -ErrorAction SilentlyContinue)
    $traceHits = $currentMatches | Select-Object -Last 15 | ForEach-Object { Redact-Text $_.Line }
    $historicalHits = @($allLogLines | Select-String -Pattern 'Traceback|致命|Error|Exception|Failed|失败' -ErrorAction SilentlyContinue).Count - $currentMatches.Count
}
if($traceHits.Count){
    Add-Check 'LOG-ERRORS' '本次启动后错误关键字' 'WARN' ($traceHits -join "`n") '把报告中的错误段发给开发助手；证书/密钥不会被读取。'
}else{
    Add-Check 'LOG-ERRORS' '本次启动后错误关键字' 'OK' "本次启动日志未发现明显错误；历史错误匹配约 $historicalHits 条（多为重启端口竞争）" ''
}

# 8. 生成报告
$statusRank = @{FAIL=3;WARN=2;OK=1}
$summary = $checks | Group-Object status | ForEach-Object { "$($_.Name)=$($_.Count)" }
$jsonData = [ordered]@{
    generated_at=(Get-Date -Format 'o')
    repair=$Repair.IsPresent
    actions=$actions
    summary=$summary
    checks=$checks
    recommendations=$recommend
    logs=$logBlocks
}
$jsonData | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $JsonPath -Encoding UTF8

$md = New-Object System.Collections.Generic.List[string]
$md.Add("# MALIVE 诊断报告") | Out-Null
$md.Add("") | Out-Null
$md.Add("- 时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')") | Out-Null
$md.Add("- 模式：$(if($Repair){'诊断并执行安全修复'}else{'只读诊断'})") | Out-Null
$md.Add("- 汇总：$($summary -join ', ')") | Out-Null
if($actions.Count){ $md.Add("- 本次修复动作：$($actions -join '；')") | Out-Null }
$md.Add("") | Out-Null
$md.Add("## 检查结果") | Out-Null
$md.Add("| ID | 项目 | 状态 | 详情 | 建议 |") | Out-Null
$md.Add("|---|---|---|---|---|") | Out-Null
foreach($c in ($checks | Sort-Object @{Expression={$statusRank[$_.status]};Descending=$true},id)){
    $detail = (Redact-Text $c.detail) -replace "`r?`n",'<br>'
    $advice = (Redact-Text $c.advice) -replace "`r?`n",'<br>'
    $md.Add("| $($c.id) | $($c.name) | $($c.status) | $detail | $advice |") | Out-Null
}
if($recommend.Count){
    $md.Add("") | Out-Null; $md.Add("## 优先处理建议") | Out-Null
    $i=1; foreach($r in ($recommend | Select-Object -Unique)){ $md.Add("$i. $(Redact-Text $r)") | Out-Null; $i++ }
}
foreach($key in @('server_tail','access_tail','watchdog_tail')){
    $md.Add("") | Out-Null; $md.Add("## $key") | Out-Null
    $md.Add('```text') | Out-Null
    $md.Add($logBlocks[$key]) | Out-Null
    $md.Add('```') | Out-Null
}
$md.Add("") | Out-Null
$md.Add("> 报告已对 token、密码、Authorization 和 URL 内嵌账号密码做脱敏；未读取 cert.pem/key.pem。") | Out-Null
$md -join "`n" | Set-Content -LiteralPath $MdPath -Encoding UTF8

[pscustomobject]@{Report=$MdPath;Json=$JsonPath;Summary=($summary -join ', ');Recommendations=$recommend} | ConvertTo-Json -Depth 4
if(-not $NoOpen){ Start-Process notepad.exe -ArgumentList "`"$MdPath`"" }
