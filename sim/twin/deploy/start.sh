#!/usr/bin/env bash
# Start the v2 house twin on the VPS: broker, house, gateway (AI agent), camera, worker, 3D viewer,
# and the multi-farm FlockGuard dashboard (port 8902): the real farm (Pi 5, gateway on 127.0.0.1:8010
# once it is connected) and this simulated farm (gateway 127.0.0.1:8002). Farms are in ~/twin/farms.json.
#   ~/twin/start.sh          start everything (stops a running copy first)
#   ~/twin/stop.sh           stop everything
# Layout: ~/twin/sim (this folder), ~/twin/gateway (flockguard/gateway), ~/twin/dashboard
# (flockguard/dashboard), logs in ~/twin/logs.
# Reachable from outside: the viewer (port 8901, WATCH-ONLY without a password; PASSWORD=1 asks for
# ~/twin/viewer.pass and allows approvals, goals and controls) and the dashboard (8902, read-only);
# the broker (1884) and the gateway API (8002) listen on 127.0.0.1 only.
set -euo pipefail
T="$HOME/twin"
SIM="$T/sim"; GW="$T/gateway"; LOG="$T/logs"; RUN="$T/run"
# Cost control: every agent run costs DeepSeek tokens (~15k). On the server the house runs in real time,
# the gateway checks once a minute and waits 15 min before asking again about the same section, and
# the agent is capped per hour and per day whoever asks (monitor, camera, worker, viewer visitors).
# The scenario page (lab.html, open to every visitor) has its own cap on top: LAB_HOUR and LAB_DAY.
#   SPEED=10 RUNS_HOUR=20 ~/twin/start.sh     to override for a demo
SPEED="${SPEED:-1}"
MONITOR_S="${MONITOR_S:-60}"
FOLLOWUP_MIN="${FOLLOWUP_MIN:-15}"
RUNS_HOUR="${RUNS_HOUR:-6}"
RUNS_DAY="${RUNS_DAY:-48}"
LAB_HOUR="${LAB_HOUR:-10}"
LAB_DAY="${LAB_DAY:-50}"
mkdir -p "$LOG" "$RUN" "$SIM/out"
"$T/stop.sh" >/dev/null 2>&1 || true

start() {   # name, then the command; runs detached, survives logout
  local name="$1"; shift
  (cd "$SIM" && setsid nohup env PYTHONIOENCODING=utf-8 PYTHONUNBUFFERED=1 "$@" >"$LOG/$name.log" 2>&1 < /dev/null &)
  sleep 0.5
  pgrep -n -u "$(id -u)" -f "$1" >"$RUN/$name.pid" || true    # newest process of that command (for status)
  echo "started $name (log $LOG/$name.log)"
}

# Viewer login: PASSWORD=1 ~/twin/start.sh asks for the user:password in ~/twin/viewer.pass;
# the default is --open, which is WATCH-ONLY: anyone with the address can watch, nobody can approve,
# send goals, change the scenario or open the gateway API docs.
AUTH=(--open)
if [ "${PASSWORD:-0}" = "1" ]; then
  if [ ! -s "$T/viewer.pass" ]; then
    umask 077
    echo "team:$(head -c 12 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 14)" >"$T/viewer.pass"
    echo "new viewer password written to $T/viewer.pass"
  fi
  AUTH=(--password-file "$T/viewer.pass")
fi

LLM=""
if ! grep -qE '^FG_LLM_API_KEY=.+' "$GW/.env" 2>/dev/null; then
  LLM="--no-llm"
  echo "NOTE: no FG_LLM_API_KEY in $GW/.env, so the gateway runs WITHOUT the AI agent."
fi

start broker   "$SIM/.venv/bin/amqtt" -c broker_house.yaml
sleep 3
start house    "$SIM/.venv/bin/python" house_node.py --port 1884 --speed "$SPEED"
sleep 4
start gateway  "$GW/.venv/bin/python" gateway_link.py --house --fresh --port 1884 --api-port 8002 --gateway "$GW" $LLM                --monitor-s "$MONITOR_S" --followup-min "$FOLLOWUP_MIN"                --max-runs-per-hour "$RUNS_HOUR" --max-runs-per-day "$RUNS_DAY" --lab-runs-per-hour "$LAB_HOUR" --lab-runs-per-day "$LAB_DAY"
start viewer   "$SIM/.venv/bin/python" viewer3d/server.py --bind 0.0.0.0 --port 8901 --mqtt-port 1884 \
               --gateway http://127.0.0.1:8002 "${AUTH[@]}"
if [ -f "$T/dashboard/dev_server.py" ]; then
  [ -s "$T/farms.json" ] || cp "$T/dashboard/farms.example.json" "$T/farms.json"
  start dashboard "$SIM/.venv/bin/python" "$T/dashboard/dev_server.py" --host 0.0.0.0 --port 8902                  --farms "$T/farms.json"
fi
sleep 8
if [ -z "$LLM" ]; then
  start camera "$SIM/.venv/bin/python" observer.py
  start worker "$SIM/.venv/bin/python" worker.py
fi
IP="$(hostname -I | awk '{print $1}')"
echo "viewer: http://$IP:8901  ($([ "${PASSWORD:-0}" = "1" ] && echo "password in $T/viewer.pass" || echo "watch-only, PASSWORD=1 to control it"))"
echo "dashboard: http://$IP:8902/?farm=sim"
