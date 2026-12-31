#requires -Version 5.1
# Malink Android 呼叫端 APK 构建脚本（不依赖 Gradle / Android Studio）
# 依赖：JDK 17 + Android SDK（platforms;android-34、build-tools;34.0.0）
# 用法：powershell -ExecutionPolicy Bypass -File build_android.ps1 [-Sdk C:\...\android-sdk] [-Jdk C:\...\jdk17\jdk-17.x]
param(
    [string]$Sdk = $(if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { 'C:\Users\Administrator\tools\android-sdk' }),
    [string]$Jdk = $(if ($env:JAVA_HOME) { $env:JAVA_HOME } else { 'C:\Users\Administrator\tools\jdk17\jdk-17.0.21.1+2' }),
    [string]$Version = '2.4.6',
    [int]$VersionCode = 246,
    [string]$Python = 'C:\Users\Administrator\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe',
    [string]$Out = ''
)
$ErrorActionPreference = 'Stop'
$ErrorActionPreference = 'Continue'
$P = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Out) { $Out = Join-Path (Split-Path -Parent (Split-Path -Parent $P)) '..\build_apps\android' }
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$Out = (Resolve-Path $Out).Path
$work = Join-Path $Out 'work'
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
New-Item -ItemType Directory -Force -Path "$work\gen", "$work\classes", "$work\dex" | Out-Null

$bt = Join-Path $Sdk 'build-tools\34.0.0'
$jar = Join-Path $Sdk 'platforms\android-34\android.jar'
foreach ($f in @("$bt\aapt2.exe", "$bt\d8.bat", "$bt\zipalign.exe", "$bt\apksigner.bat", $jar, "$Jdk\bin\javac.exe", "$Jdk\bin\keytool.exe")) {
    if (-not (Test-Path $f)) { Write-Host "缺少依赖: $f"; exit 2 }
}
$env:JAVA_HOME = $Jdk
$env:PATH = "$Jdk\bin;$env:PATH"

Write-Host '[1/7] aapt2 编译资源'
& "$bt\aapt2.exe" compile --dir "$P\res" -o "$work\res.zip"
if ($LASTEXITCODE -ne 0) { exit 3 }

Write-Host '[2/7] aapt2 链接清单与资源'
$assetArgs = @()
if (Test-Path (Join-Path $P 'assets')) { $assetArgs += @('-A', (Join-Path $P 'assets')) }
& "$bt\aapt2.exe" link -o "$work\base.apk" -I $jar --manifest "$P\AndroidManifest.xml" -R "$work\res.zip" --java "$work\gen" --min-sdk-version 24 --target-sdk-version 34 --version-code $VersionCode --version-name $Version --auto-add-overlay @assetArgs
if ($LASTEXITCODE -ne 0) { exit 4 }

Write-Host '[3/7] javac 编译 Java 源码'
$srcs = @("$P\src\com\malink\app\MainActivity.java") + @(Get-ChildItem "$work\gen" -Recurse -Filter '*.java' | ForEach-Object { $_.FullName })
& "$Jdk\bin\javac.exe" --release 8 -encoding UTF-8 -classpath $jar -d "$work\classes" @srcs 2>&1 | Where-Object { $_ -notmatch 'bootstrap class path|^Note:' }
if ($LASTEXITCODE -ne 0) { exit 5 }

Write-Host '[4/7] d8 生成 classes.dex'
$cls = Get-ChildItem "$work\classes" -Recurse -Filter '*.class' | ForEach-Object { $_.FullName }
& "$bt\d8.bat" --release --min-api 24 --lib $jar --output "$work\dex" @cls
if ($LASTEXITCODE -ne 0) { exit 6 }
if (-not (Test-Path "$work\dex\classes.dex")) { Write-Host 'd8 未产出 classes.dex'; exit 6 }

Write-Host '[5/7] 把 classes.dex 写入 APK'
$pyExe = $Python
if (-not (Test-Path -LiteralPath $pyExe)) {
    $pyCmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pyCmd -and $pyCmd.Source -and (Test-Path -LiteralPath $pyCmd.Source)) {
        $pyExe = $pyCmd.Source
    }
}
if (-not (Test-Path -LiteralPath $pyExe)) { Write-Host "缺少 Python: $pyExe"; exit 10 }
& $pyExe -c "import zipfile,sys; z=zipfile.ZipFile(sys.argv[1],'a',zipfile.ZIP_DEFLATED); z.write(sys.argv[2],'classes.dex'); z.close()" "$work\base.apk" "$work\dex\classes.dex"
if ($LASTEXITCODE -ne 0) { exit 7 }

Write-Host '[6/7] zipalign 对齐'
& "$bt\zipalign.exe" -f -p 4 "$work\base.apk" "$work\aligned.apk"
if ($LASTEXITCODE -ne 0) { exit 8 }

Write-Host '[7/7] apksigner 签名'
$ks = Join-Path $P 'keystore\malink.keystore'
if (-not (Test-Path $ks)) {
    New-Item -ItemType Directory -Force -Path (Split-Path $ks) | Out-Null
    & "$Jdk\bin\keytool.exe" -genkeypair -keystore $ks -alias malink -keyalg RSA -keysize 2048 -validity 10000 -storepass malink2026 -keypass malink2026 -dname 'CN=Malink, OU=Malink, O=Malink, C=CN' 2>&1 | Out-Null
}
$final = Join-Path $Out ("MALIVE-Android-{0}.apk" -f $Version)
if (Test-Path $final) { Remove-Item $final -Force }
& "$bt\apksigner.bat" sign --ks $ks --ks-key-alias malink --ks-pass 'pass:malink2026' --key-pass 'pass:malink2026' --out $final "$work\aligned.apk"
if ($LASTEXITCODE -ne 0) { exit 9 }
& "$bt\apksigner.bat" verify --print-certs $final 2>&1 | Select-Object -First 4
& "$bt\aapt2.exe" dump badging $final 2>&1 | Select-Object -First 3
Write-Host ("APK 完成: {0}  ({1:N2} MB)" -f $final, ((Get-Item $final).Length / 1MB))