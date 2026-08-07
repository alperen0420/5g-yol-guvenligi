$ErrorActionPreference = "Stop"

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
Set-Location $repoRoot
$env:PYTHONPATH = Join-Path $repoRoot "src"

python -m uvicorn final_backend.app:create_app `
  --factory `
  --host 0.0.0.0 `
  --port 8080 `
  --proxy-headers `
  --forwarded-allow-ips "*"
