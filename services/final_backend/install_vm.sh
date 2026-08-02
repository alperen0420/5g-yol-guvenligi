#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"

if ! python3 -c 'import ensurepip' >/dev/null 2>&1; then
  sudo apt-get update
  sudo apt-get install -y python3-venv
fi

python3 -m venv --clear .venv-backend
.venv-backend/bin/python -m pip install --upgrade pip
.venv-backend/bin/pip install -r services/final_backend/requirements.txt

if [[ ! -f services/final_backend/final-backend.env ]]; then
  cp services/final_backend/final-backend.env.example services/final_backend/final-backend.env
  chmod 600 services/final_backend/final-backend.env
  echo "Open Gateway degerlerini services/final_backend/final-backend.env dosyasina yazin." >&2
fi

chmod +x services/final_backend/run.sh
sudo install -d -m 0750 -o "$USER" -g "$USER" /data/final-backend /data/final-backend/runs
sudo install -m 0644 \
  services/final_backend/final-backend@.service \
  /etc/systemd/system/final-backend@.service
if getent group docker >/dev/null; then
  sudo usermod -aG docker "$USER"
else
  echo "Docker grubu bulunamadi; Docker Engine kurulumunu denetleyin." >&2
  exit 1
fi
sudo systemctl daemon-reload
sudo systemctl enable "final-backend@${USER}.service"

echo "Kurulum tamamlandi. Yapilandirmadan sonra su komutu calistirin:"
echo "sudo systemctl restart final-backend@${USER}.service"
