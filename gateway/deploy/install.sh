#!/usr/bin/env bash
# Set up the FlockGuard gateway on a Raspberry Pi (Raspberry Pi OS Bookworm).
# Run from the repo:   cd flockguard/gateway && sudo -E ./deploy/install.sh
# Safe to run again.  It does NOT change the network: see the static-IP note at the end.
set -euo pipefail

GW_DIR="$(cd "$(dirname "$0")/.." && pwd)"
RUN_USER="${SUDO_USER:-$(id -un)}"
MQTT_USER="flockguard"

if [[ $EUID -ne 0 ]]; then echo "run with sudo: sudo -E $0"; exit 1; fi

echo "== packages"
apt-get update -q
apt-get install -y -q mosquitto mosquitto-clients python3-venv

echo "== python environment"
sudo -u "$RUN_USER" python3 -m venv "$GW_DIR/.venv"
sudo -u "$RUN_USER" "$GW_DIR/.venv/bin/pip" install -q -r "$GW_DIR/requirements.txt"

echo "== settings"
if [[ ! -f "$GW_DIR/.env" ]]; then
  sudo -u "$RUN_USER" cp "$GW_DIR/.env.example" "$GW_DIR/.env"
  echo "   created gateway/.env from .env.example: fill in the keys"
fi
chmod 600 "$GW_DIR/.env"
sed -i 's/^FG_BUS=.*/FG_BUS=mqtt/' "$GW_DIR/.env"

echo "== mosquitto (password login)"
install -m 644 "$GW_DIR/deploy/mosquitto-flockguard.conf" /etc/mosquitto/conf.d/flockguard.conf
if ! grep -q "^FG_MQTT_PASSWORD=." "$GW_DIR/.env"; then
  PASS="$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20)"
  sed -i "s/^FG_MQTT_USER=.*/FG_MQTT_USER=$MQTT_USER/; s/^FG_MQTT_PASSWORD=.*/FG_MQTT_PASSWORD=$PASS/" "$GW_DIR/.env"
  echo "   MQTT user '$MQTT_USER' created. Its password is in gateway/.env (FG_MQTT_PASSWORD);"
  echo "   give it to the firmware owner for secrets.h. It is not printed here."
fi
PASS="$(grep '^FG_MQTT_PASSWORD=' "$GW_DIR/.env" | cut -d= -f2- | cut -d' ' -f1)"
touch /etc/mosquitto/flockguard.passwd
mosquitto_passwd -b /etc/mosquitto/flockguard.passwd "$MQTT_USER" "$PASS"
chown mosquitto:mosquitto /etc/mosquitto/flockguard.passwd
chmod 600 /etc/mosquitto/flockguard.passwd
systemctl enable --now mosquitto
systemctl restart mosquitto

echo "== gateway service"
sed "s#__USER__#$RUN_USER#; s#__DIR__#$GW_DIR#g" "$GW_DIR/deploy/flockguard-gateway.service" \
  > /etc/systemd/system/flockguard-gateway.service
systemctl daemon-reload
systemctl enable --now flockguard-gateway
systemctl restart flockguard-gateway

echo "== check"
sleep 3
systemctl --no-pager --lines=0 status mosquitto flockguard-gateway | grep -E "●|Active:"
curl -sf http://localhost:8000/readings >/dev/null && echo "   API ok: http://$(hostname -I | awk '{print $1}'):8000/docs" \
  || echo "   API not answering yet: journalctl -u flockguard-gateway -n 50"

cat <<'NOTE'

Static IP (do it once, on the Pi's screen or over SSH you can afford to lose):
  nmcli con show                                   # find the Wi-Fi/Ethernet connection name
  sudo nmcli con mod "<name>" ipv4.method manual ipv4.addresses 192.168.1.50/24 \
       ipv4.gateway 192.168.1.1 ipv4.dns 192.168.1.1
  sudo nmcli con up "<name>"
Use an address that fits the mock-up router. Reboot test: sudo reboot, then
the API and MQTT must come back on their own (Issue #4).
NOTE
