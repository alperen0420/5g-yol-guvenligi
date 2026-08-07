[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)]
  [ValidatePattern('^https?://[^\s]+/api/v1/?$')]
  [string]$ApiBase,

  [Parameter(Mandatory = $true)]
  [ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9._/-]*@sha256:[a-fA-F0-9]{64}$')]
  [string]$DockerImage,

  [Parameter(Mandatory = $true)]
  [ValidatePattern('^(sha256:)?[a-fA-F0-9]{64}$')]
  [string]$DockerSha256,

  [string]$HlsUrl = 'https://teknofest-arge-turkcell.ercdn.net/hls/4/pZ/faz2/faz2.smil/playlist.m3u8'
)

$ErrorActionPreference = 'Stop'
$bundleRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$appRoot = Join-Path $bundleRoot 'app1'
$normalizedDigest = if ($DockerSha256.StartsWith('sha256:')) {
  $DockerSha256.ToLowerInvariant()
} else {
  "sha256:$($DockerSha256.ToLowerInvariant())"
}

if (-not $DockerImage.ToLowerInvariant().EndsWith("@$normalizedDigest")) {
  throw 'DockerImage ile DockerSha256 aynı repo digest değerini göstermelidir.'
}

$env:EXPO_PUBLIC_TRAFIK_YZ_MODE = 'live'
$env:EXPO_PUBLIC_API_BASE = $ApiBase.TrimEnd('/')
$env:EXPO_PUBLIC_DOCKER_IMAGE_NAME = $DockerImage
$env:EXPO_PUBLIC_DOCKER_IMAGE_SHA256 = $normalizedDigest
$env:EXPO_PUBLIC_HLS_URL = $HlsUrl
$env:EXPO_PUBLIC_REQUIRE_CELLULAR = 'true'
$env:EXPO_PUBLIC_BLOCK_WIFI_DURING_NV = 'true'
$env:EXPO_PUBLIC_QOD_DURATION_SECONDS = '300'
$env:EXPO_PUBLIC_RECORDING_DURATION_SECONDS = '113.92'
$env:EXPO_PUBLIC_RECORDING_DEADLINE_SECONDS = '300'

Push-Location $appRoot
try {
  npm ci
  npm run android:release
  $apk = Join-Path $appRoot 'dist\trafik-yz-final-release.apk'
  if (-not (Test-Path $apk)) {
    throw "Final APK beklenen yolda bulunamadı: $apk"
  }
  $hash = (Get-FileHash -Algorithm SHA256 $apk).Hash.ToLowerInvariant()
  Write-Host "Final APK hazır: $apk"
  Write-Host "SHA-256: $hash"
} finally {
  Pop-Location
}
