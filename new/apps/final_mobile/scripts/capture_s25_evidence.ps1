[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ApkPath,

    [string]$OutputDirectory = ""
)

$ErrorActionPreference = "Stop"
$packageName = "com.teknofest.openaikey.yol_guvenligi_final"

if (-not (Get-Command adb -ErrorAction SilentlyContinue)) {
    throw "adb is not on PATH. Install Android Platform Tools first."
}

$apk = (Resolve-Path -LiteralPath $ApkPath).Path
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Join-Path (Split-Path $apk -Parent) "galaxy-s25-evidence"
} elseif (-not [IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path (Get-Location) $OutputDirectory
}
$outputRoot = [IO.Path]::GetFullPath($OutputDirectory)
[IO.Directory]::CreateDirectory($outputRoot) | Out-Null

$deviceLines = @(
    & adb devices |
        Where-Object { $_ -match "\tdevice$" }
)
if ($LASTEXITCODE -ne 0 -or $deviceLines.Count -ne 1) {
    throw "Connect exactly one authorized Android device."
}
$serial = ($deviceLines[0] -split "\s+")[0]

function Invoke-Adb {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments)

    & adb -s $serial @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "adb command failed: $($Arguments -join ' ')"
    }
}

$model = (Invoke-Adb shell getprop ro.product.model).Trim()
$marketName = (Invoke-Adb shell getprop ro.product.marketname).Trim()
$androidVersion = (Invoke-Adb shell getprop ro.build.version.release).Trim()
$buildFingerprint = (Invoke-Adb shell getprop ro.build.fingerprint).Trim()
if ($model -notmatch "^SM-S93[168]") {
    throw "The connected device is '$model', not a Galaxy S25/S25+/S25 Ultra."
}

Invoke-Adb install -r $apk
Invoke-Adb shell am force-stop $packageName
Invoke-Adb shell monkey -p $packageName -c android.intent.category.LAUNCHER 1

function Capture-Step {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Instruction
    )

    $stamp = [DateTime]::UtcNow.ToString("yyyyMMdd-HHmmss")
    $remote = "/sdcard/${Name}-${stamp}.mp4"
    $local = Join-Path $outputRoot "$Name.mp4"
    $arguments = @(
        "-s", $serial,
        "shell", "screenrecord",
        "--bit-rate", "12000000",
        "--time-limit", "180",
        $remote
    )
    $process = Start-Process -FilePath adb -ArgumentList $arguments -PassThru -NoNewWindow
    Write-Host ""
    Write-Host $Instruction
    Read-Host "Adım görünür biçimde tamamlanınca Enter'a basın" | Out-Null
    & adb -s $serial shell pkill -INT screenrecord 2>$null
    try {
        Wait-Process -Id $process.Id -Timeout 15 -ErrorAction Stop
    } catch {
        & adb -s $serial shell killall -INT screenrecord 2>$null
        Wait-Process -Id $process.Id -Timeout 15
    }
    Invoke-Adb pull $remote $local
    if (-not (Test-Path -LiteralPath $local -PathType Leaf)) {
        throw "Evidence recording was not pulled: $Name"
    }
    Invoke-Adb shell rm $remote
}

Capture-Step `
    -Name "01-nv-qod-hls" `
    -Instruction "Show /health ready, E.164 NV in the external browser, deep-link return, 300 s QoD, measured throughput, and HLS playback."
Capture-Step `
    -Name "02-mp4-lifebox" `
    -Instruction "Start MP4 recording, show the playable result within the deadline, open Android Sharesheet, select Lifebox, and show the Lifebox hand-off."
Capture-Step `
    -Name "03-upload-processing" `
    -Instruction "Upload the same MP4; show the disabled upload button, HTTP 202 + runId, re-enabled button, and 'Devam Ediyor...' for that runId."
Capture-Step `
    -Name "04-same-run-results" `
    -Instruction "Return after inference completes; refresh the exact same runId and show DONE plus results.json."

$artifacts = @($apk) + @(
    Get-ChildItem -LiteralPath $outputRoot -Filter "*.mp4" |
        Sort-Object Name |
        Select-Object -ExpandProperty FullName
)
$hashes = @(
    foreach ($artifact in $artifacts) {
        $hash = Get-FileHash -LiteralPath $artifact -Algorithm SHA256
        [ordered]@{
            file = [IO.Path]::GetFileName($artifact)
            sha256 = $hash.Hash.ToLowerInvariant()
        }
    }
)
$manifest = [ordered]@{
    capturedAtUtc = [DateTime]::UtcNow.ToString("o")
    serial = $serial
    model = $model
    marketName = $marketName
    androidVersion = $androidVersion
    buildFingerprint = $buildFingerprint
    packageName = $packageName
    artifacts = $hashes
}
$manifest | ConvertTo-Json -Depth 8 | Set-Content `
    -LiteralPath (Join-Path $outputRoot "device-evidence-manifest.json") `
    -Encoding UTF8

Write-Host "Evidence: $outputRoot"
