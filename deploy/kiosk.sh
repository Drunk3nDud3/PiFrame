#!/bin/bash
set -euo pipefail
KEY=$(cat /etc/piframe/kiosk-key)
READY=false
for i in {1..30}; do
  if curl --noproxy '*' --silent --fail --connect-timeout 2 --max-time 3 http://127.0.0.1:8080/healthz >/dev/null; then
    READY=true
    break
  fi
  sleep 2
done
"$READY" || { echo "PiFrame backend not ready; systemd will retry." >&2; exit 1; }
if [[ "$(cat /etc/piframe/kiosk-mode 2>/dev/null || echo lite)" == "lite" ]]; then
  cd /opt/piframe/current
  exec cage -s -- /opt/piframe/venv/bin/python -m piframe.native_player --key-file /etc/piframe/kiosk-key
fi
exec cage -s -- chromium --ozone-platform=wayland --kiosk --no-first-run --no-default-browser-check --disable-session-crashed-bubble "http://127.0.0.1:8080/kiosk#${KEY}"
