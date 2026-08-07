#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "Usage: $0 <http(s)://live-backend> [output-directory]" >&2
  exit 2
fi

backend_url="${1%/}"
if [[ ! "$backend_url" =~ ^https?://[^/]+ ]]; then
  echo "Backend URL must be an absolute http:// or https:// URL." >&2
  exit 2
fi

for command_name in flutter curl python3 sha256sum; do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    echo "Required command is missing: $command_name" >&2
    exit 1
  fi
done

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
app_root="$(cd -- "$script_dir/.." && pwd)"
output_root="${2:-$app_root/deliverables}"
mkdir -p -- "$output_root"

health_json="$(curl --fail --silent --show-error --max-time 20 "$backend_url/health")"
printf '%s' "$health_json" | python3 -c '
import json, sys
health = json.load(sys.stdin)
required = ("ready", "backendReachable", "gatewayReady")
if not all(health.get(key) is True for key in required):
    raise SystemExit("Live readiness failed: " + json.dumps(health, ensure_ascii=False))
'

cd -- "$app_root"
flutter --version
flutter doctor -v
flutter pub get
flutter analyze
flutter test
flutter build apk --release "--dart-define=FINAL_BACKEND_URL=$backend_url"

built_apk="$app_root/build/app/outputs/flutter-apk/app-release.apk"
if [[ ! -s "$built_apk" ]]; then
  echo "Flutter reported success but app-release.apk is missing or empty." >&2
  exit 1
fi

apk="$output_root/trafik-yz-final-release.apk"
cp -- "$built_apk" "$apk"
(
  cd -- "$output_root"
  sha256sum "$(basename -- "$apk")" >"$(basename -- "$apk").sha256"
)

python3 - "$apk" "$backend_url" "$health_json" "$output_root/release-manifest.json" <<'PY'
import hashlib
import json
import pathlib
import sys
from datetime import datetime, timezone

apk = pathlib.Path(sys.argv[1])
backend_url = sys.argv[2]
health = json.loads(sys.argv[3])
destination = pathlib.Path(sys.argv[4])
manifest = {
    "artifact": apk.name,
    "sha256": hashlib.sha256(apk.read_bytes()).hexdigest(),
    "backendUrl": backend_url,
    "builtAtUtc": datetime.now(timezone.utc).isoformat(),
    "health": health,
}
destination.write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY

echo "APK: $apk"
echo "SHA-256: $(sha256sum "$apk" | cut -d ' ' -f 1)"
