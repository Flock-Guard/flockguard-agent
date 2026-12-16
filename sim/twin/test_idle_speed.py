"""The 3D viewer puts an unwatched house back to x1 (viewer3d/server.py idle_reset_due).

    .venv\\Scripts\\python test_idle_speed.py
"""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "viewer3d"))
import server  # noqa: E402

ok = fail = 0


def check(name, cond):
    global ok, fail
    ok += bool(cond)
    fail += not cond
    print(("PASS " if cond else "FAIL ") + name)


def hub(speed, clients=0, ago=0.0):
    h = server.Hub.__new__(server.Hub)          # no MQTT connection
    h.lock = threading.Lock()
    h.clients = [object()] * clients
    h.speed = speed
    h.last_client = time.time() - ago
    return h


IDLE = 600
check("x30, nobody for 11 min, gateway idle too -> reset", server.idle_reset_due(hub(30, ago=660), IDLE, 700))
check("x1 is left alone", not server.idle_reset_due(hub(1, ago=9999), IDLE, 9999))
check("a 3D page is connected -> keep x30", not server.idle_reset_due(hub(30, clients=1, ago=9999), IDLE, 9999))
check("3D page closed 5 min ago -> keep", not server.idle_reset_due(hub(30, ago=300), IDLE, 9999))
check("dashboard asked 2 min ago -> keep", not server.idle_reset_due(hub(30, ago=9999), IDLE, 120))
check("gateway unreadable -> go by the 3D page alone", server.idle_reset_due(hub(10, ago=700), IDLE, None))
check("watched_ago is 0 while a page is connected", hub(5, clients=2, ago=999).watched_ago() == 0)

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
