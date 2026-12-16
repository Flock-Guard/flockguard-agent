#!/usr/bin/env bash
# Restart only the multi-farm dashboard (port 8902), leaving the twin running.
T="$HOME/twin"
pkill -f "$T/dashboard/dev_server.py"; sleep 1
[ -s "$T/farms.json" ] || cp "$T/dashboard/farms.example.json" "$T/farms.json"
cd "$T/sim" && setsid nohup env PYTHONUNBUFFERED=1 "$T/sim/.venv/bin/python" "$T/dashboard/dev_server.py" \
  --host 0.0.0.0 --port 8902 --farms "$T/farms.json" >"$T/logs/dashboard.log" 2>&1 </dev/null &
