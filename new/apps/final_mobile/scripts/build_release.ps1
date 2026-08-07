[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$BackendUrl,

    [string]$OutputDirectory = ""
)

$ErrorActionPreference = "Stop"

function Invoke-Flutter {
    param([Parameter(Mandatory = $true)][string[]]$Arguments)

    & flutter @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "flutter $($Arguments -join ' ') exited with code $LASTEXITCODE"
    }
}

if (-not (Get-Command flutter -ErrorAction SilentlyContinue)) {
    throw "Flutter is not on PATH. Install the stable Flutter SDK first."
}

$backend = $BackendUrl.Trim().TrimEnd("/")
$parsedBackend = [Uri]::new($backend, [UriKind]::Absolute)
if ($parsedBackend.Scheme -notin @("http", "https") -or -not $parsedBackend.Host) {
    throw "BackendUrl must be an absolute http:// or https:// URL."
}

$health = Invoke-RestMethod -Uri "$backend/health" -Method Get -TimeoutSec 20
if (
    $health.ready -ne $true -or
    $health.backendReachable -ne $true -or
    $health.gatewayReady -ne $true
) {
    throw "Live readiness failed: $($health | ConvertTo-Json -Depth 8 -Compress)"
}

$appRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ([string]::IsNullOrWhiteSpace($OutputDirectory)) {
    $OutputDirectory = Join-Path $appRoot "deliverables"
} elseif (-not [IO.Path]::IsPathRooted($OutputDirectory)) {
    $OutputDirectory = Join-Path (Get-Location) $OutputDirectory
}
$outputRoot = [IO.Path]::GetFullPath($OutputDirectory)
[IO.Directory]::CreateDirectory($outputRoot) | Out-Null

Push-Location $appRoot
try {
    Invoke-Flutter -Arguments @("--version")
    Invoke-Flutter -Arguments @("doctor", "-v")
    Invoke-Flutter -Arguments @("pub", "get")
    Invoke-Flutter -Arguments @("analyze")
    Invoke-Flutter -Arguments @("test")
    Invoke-Flutter -Arguments @(
        "build",
        "apk",
        "--release",
        "--dart-define=FINAL_BACKEND_URL=$backend"
    )
} finally {
    Pop-Location
}

$builtApk = Join-Path $appRoot "build\app\outputs\flutter-apk\app-release.apk"
if (-not (Test-Path -LiteralPath $builtApk -PathType Leaf)) {
    throw "Flutter reported success but app-release.apk was not found."
}

$apk = Join-Path $outputRoot "trafik-yz-final-release.apk"
Copy-Item -LiteralPath $builtApk -Destination $apk -Force
$hash = Get-FileHash -LiteralPath $apk -Algorithm SHA256
$hashLine = "$($hash.Hash.ToLowerInvariant())  $([IO.Path]::GetFileName($apk))"
Set-Content -LiteralPath "$apk.sha256" -Value $hashLine -Encoding Ascii

$manifest = [ordered]@{
    artifact = [IO.Path]::GetFileName($apk)
    sha256 = $hash.Hash.ToLowerInvariant()
    backendUrl = $backend
    builtAtUtc = [DateTime]::UtcNow.ToString("o")
    health = $health
}
$manifest | ConvertTo-Json -Depth 10 | Set-Content `
    -LiteralPath (Join-Path $outputRoot "release-manifest.json") `
    -Encoding UTF8

Write-Host "APK: $apk"
Write-Host "SHA-256: $($hash.Hash.ToLowerInvariant())"
