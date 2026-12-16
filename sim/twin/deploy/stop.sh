#!/usr/bin/env bash
# Stop everything ~/twin/start.sh started: every process running from the twin's two venvs.
T="$HOME/twin"
pat="$T/(sim|gateway)/\.venv/bin/"
pkill -TERM -u "$(id -u)" -f "$pat" 2>/dev/null
for _ in 1 2 3 4 5 6 7 8 9 10; do
  pgrep -u "$(id -u)" -f "$pat" >/dev/null || break
  sleep 0.5
done
pkill -KILL -u "$(id -u)" -f "$pat" 2>/dev/null
rm -f "$T"/run/*.pid
echo "stopped"
