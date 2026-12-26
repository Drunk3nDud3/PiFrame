#!/bin/bash
# Initial install only. Existing installations are not overwritten.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
KIOSK=false
KIOSK_MODE=browser
case "${1:-}" in
  "") ;;
  --kiosk) KIOSK=true ;;
  --kiosk-lite) KIOSK=true; KIOSK_MODE=lite ;;
  *) echo "Usage: sudo bash install.sh [--kiosk | --kiosk-lite]" >&2; exit 2 ;;
esac
[[ $EUID -eq 0 ]] || { echo "Run with sudo." >&2; exit 1; }
[[ -r /etc/os-release ]] || exit 1
source /etc/os-release
[[ "${VERSION_CODENAME:-}" == "trixie" ]] || { echo "Alpha targets Raspberry Pi OS / Debian 13 (Trixie)." >&2; exit 1; }
[[ "$(dpkg --print-architecture)" =~ ^(armhf|arm64|amd64)$ ]] || { echo "Unsupported architecture." >&2; exit 1; }
if [[ -e /opt/piframe || -e /var/lib/piframe/config.json || -e /etc/systemd/system/piframe.service ]]; then
  echo "An installation or partial installation already exists. No files have been overwritten. See docs." >&2
  exit 1
fi
echo "Installing PiFrame dependencies (internet access required)..."
apt-get update
apt-get install -y --no-install-recommends python3 python3-venv python3-pip python3-dev build-essential pkg-config libjpeg-dev zlib1g-dev libffi-dev libssl-dev python3-cryptography python3-cffi curl ca-certificates
if "$KIOSK"; then
  apt-get install -y --no-install-recommends cage fonts-noto-color-emoji fonts-dejavu-core libpam-systemd
  if [[ "$KIOSK_MODE" == "lite" ]]; then
    apt-get install -y --no-install-recommends python3-pygame
  else
    apt-get install -y --no-install-recommends chromium
  fi
fi
id piframe >/dev/null 2>&1 || useradd --system --user-group --home-dir /var/lib/piframe --shell /usr/sbin/nologin piframe
install -d -m 0755 /opt/piframe
install -d -o piframe -g piframe -m 0700 /var/lib/piframe
VERSION=$(python3 -c 'from piframe import __version__; print(__version__)')
[[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-z]+\.[0-9]+)?$ ]] || exit 1
install -d -m 0755 "/opt/piframe/releases/$VERSION" /opt/piframe/updater
cp -R piframe "/opt/piframe/releases/$VERSION/"
install -m 0644 requirements.txt "/opt/piframe/releases/$VERSION/requirements.txt"
ln -s "releases/$VERSION" /opt/piframe/current
install -m 0644 deploy/updater_runner.py deploy/state_backup.py /opt/piframe/updater/
install -m 0644 piframe/update.py /opt/piframe/updater/update_verify.py
install -d -m 0770 -o root -g piframe /var/lib/piframe-update-inbox
install -d -m 0755 -o root -g root /var/lib/piframe-update-status
install -d -m 0755 -o root -g root /etc/piframe
# The release public key is provisioned explicitly by the system administrator.
for unit in piframe-update.path piframe-update.service piframe-update-recover.service; do
  install -m 0644 "deploy/$unit" "/etc/systemd/system/$unit"
done
install -m 0644 requirements.txt /opt/piframe/requirements.txt
python3 -m venv --system-site-packages /opt/piframe/venv
/opt/piframe/venv/bin/pip install -r /opt/piframe/requirements.txt
install -m 0644 deploy/piframe.service /etc/systemd/system/piframe.service
# Generate the config as the service user; command outputs the one-time setup code locally.
SETUP_CODE=$(cd /opt/piframe/current && /usr/sbin/runuser -u piframe -- /opt/piframe/venv/bin/python -m piframe --data /var/lib/piframe --setup-code)
if "$KIOSK"; then
  id piframe-display >/dev/null 2>&1 || useradd --system --user-group --create-home --home-dir /var/lib/piframe-display --shell /usr/sbin/nologin piframe-display
  # The public verification key remains readable by the web service; the kiosk key has separate restricted permissions.
  (cd /opt/piframe/current && /usr/sbin/runuser -u piframe -- /opt/piframe/venv/bin/python -m piframe --data /var/lib/piframe --kiosk-code) > /etc/piframe/kiosk-key
  printf "%s\n" "$KIOSK_MODE" >/etc/piframe/kiosk-mode
  chmod 0644 /etc/piframe/kiosk-mode
  chown root:piframe-display /etc/piframe/kiosk-key
  chmod 0640 /etc/piframe/kiosk-key
  install -m 0755 deploy/kiosk.sh /usr/local/bin/piframe-kiosk
  install -m 0644 deploy/piframe-kiosk.service /etc/systemd/system/piframe-kiosk.service
fi
(cd /opt/piframe/current && /usr/sbin/runuser -u piframe -- /opt/piframe/venv/bin/python -m piframe.geo --data /var/lib/piframe) || echo "Offline place index deferred until first GPS image."
systemctl daemon-reload
systemctl enable --now piframe-update-recover.service
systemctl enable --now piframe-update.path
systemctl enable --now piframe.service
if "$KIOSK"; then
  # The kiosk occupies local tty1. SSH and other virtual terminals remain available.
  systemctl enable --now piframe-kiosk.service
fi
echo "PiFrame installed."
echo "Open http://$(hostname -I | awk '{print $1}'):8080/ in a browser on your trusted LAN."
echo "One-time setup code:"
printf "%s\n" "$SETUP_CODE"
echo "Keep the setup code private. Create your administrator password and configure your NAS."
