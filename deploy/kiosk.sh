#!/bin/bash
set -euo pipefail
KEY=$(cat /etc/piframe/kiosk-key)
for i in {1..30}; do
  if curl --silent --fail http://127.0.0.1:8080/kiosk >/dev/null; then break; fi
  sleep 2
done
if [[ "$(cat /etc/piframe/kiosk-mode 2>/dev/null || echo browser)" == "lite" ]]; then
  cd /opt/piframe/current
  exec cage -s -- /opt/piframe/venv/bin/python -m piframe.native_player --key-file /etc/piframe/kiosk-key
fi
exec cage -s -- chromium --ozone-platform=wayland --kiosk --no-first-run --no-default-browser-check --disable-session-crashed-bubble "http://127.0.0.1:8080/kiosk#${KEY}"
