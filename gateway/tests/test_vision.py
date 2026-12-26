"""The top-view camera's reading (vision.py, camera branch): layout, signs, still birds, the API."""
import json
import random

from fastapi.testclient import TestClient

from flockguard.app import Gateway, create_api
from flockguard.bus import SimBus
from flockguard.config import Config
from flockguard.db import DB
from flockguard.notify import ConsoleNotifier
from flockguard.vision import FlockView
from flockguard.weather import FixedWeather

BOX = {"x0": 2.9, "y0": 4.4, "x1": 7.1, "y1": 7.6, "share": 0.111}   # 4.2 × 3.2 m over the stove at (5, 6)
STOVE = [5.0, 6.0]


def frame(t, birds, stove=True):
    return {"t": t, "view": BOX, "scene": {"stove": STOVE if stove else None}, "birds": birds}


def spread(n, seed=1):
    r = random.Random(seed)
    return [[r.uniform(3.0, 7.0), r.uniform(4.5, 7.5)] for _ in range(n)]


def huddle(n, seed=2):
    r = random.Random(seed)
    return [[5.6 + r.uniform(-0.5, 0.5), 6.0 + r.uniform(-0.4, 0.4)] for _ in range(n)]


def view(birds=500, still_min=30):
    return FlockView(lambda: birds, still_min=still_min)


def feed(v, birds_fn, frames=5, t0=0.0, step=60.0, stove=True):
    for i in range(frames):
        assert v.add("1", frame(t0 + i * step, birds_fn(i), stove), now=1000.0 + i)


def test_no_frames_is_off_and_says_so():
    v = view()
    r = v.reading("1", now=0)
    assert not v.enabled and r["frames"] == 0 and r["layout"] == "unknown" and r["sign"] is None


def test_even_spread_is_even_and_no_sign():
    v = view()                                   # 500 birds × 0.111 = 55 expected in view
    feed(v, lambda i: spread(55, i))
    r = v.reading("1", now=1005)
    assert r["layout"] == "even" and r["sign"] is None and r["confirmed"]
    assert 0.8 < r["ratio"] < 1.2 and r["expected_if_even"] == 55.5


def test_huddled_at_the_stove_is_a_sign_of_cold():
    v = view()
    feed(v, lambda i: huddle(130, i))
    r = v.reading("1", now=1005)
    assert r["layout"] == "huddled" and r["sign"] == "cold" and r["confirmed"]
    assert r["sign_ar"] == "متلاصقة عند الدفاية: علامة برد"


def test_many_birds_standing_apart_is_no_sign():
    v = view()                                   # 3x the even count, but 25 cm apart: comfortable chicks gather
    feed(v, lambda i: [[3.1 + (k % 16) * 0.25, 4.6 + (k // 16) * 0.25] for k in range(165)])
    r = v.reading("1", now=1005)
    assert r["ratio"] > 2.5 and r["layout"] == "even" and r["sign"] is None


def test_a_huddle_away_from_the_stove_is_still_cold():
    v = view()                                   # fewer birds than an even spread, but pressed together
    feed(v, lambda i: [[3.2 + (k % 6) * 0.1, 4.6 + (k // 6) * 0.1] for k in range(30)])
    r = v.reading("1", now=1005)
    assert r["ratio"] < 1 and r["layout"] == "huddled" and r["sign_ar"] == "متلاصقة: علامة برد"


def test_undercounted_huddle_still_counts_as_crowded_when_close():
    v = view()                                   # merged huddle: only 1.5 × expected seen, but 8 cm apart
    feed(v, lambda i: [[5.0 + (k % 10) * 0.08, 6.0 + (k // 10) * 0.08] for k in range(80)])
    r = v.reading("1", now=1005)
    assert r["layout"] == "huddled" and r["nn_m"] <= 0.16


def test_few_birds_under_the_camera_is_no_sign():
    v = view()
    feed(v, lambda i: spread(6, i))
    r = v.reading("1", now=1005)
    assert r["layout"] == "few" and r["sign"] is None


def test_without_the_stove_in_view_a_huddle_is_cold_without_naming_the_stove():
    v = view()
    feed(v, lambda i: huddle(130, i), stove=False)
    r = v.reading("1", now=1005)
    assert r["layout"] == "huddled" and r["sign"] == "cold" and "الدفاية" not in r["sign_ar"]


def test_small_flock_cannot_be_judged():
    v = view(birds=30)                           # 3 birds would be in view: no judgement
    feed(v, lambda i: spread(3, i))
    assert v.reading("1", now=1005)["layout"] == "unknown"


def test_one_frame_is_not_confirmed_and_a_change_needs_three():
    v = view()
    feed(v, lambda i: spread(55, i), frames=4)
    v.add("1", frame(300, huddle(130)), now=1010)
    r = v.reading("1", now=1010)
    assert not r["confirmed"]                    # 4 even frames then 1 crowded: not confirmed either way


def test_a_bird_that_does_not_move_is_flagged_after_30_minutes():
    v = view()
    for i in range(36):                          # one frame a minute for 35 minutes
        birds = spread(54, 100 + i) + [[4.0 + random.Random(i).uniform(-0.02, 0.02), 5.0]]
        v.add("1", frame(i * 60.0, birds), now=2000.0 + i)
    r = v.reading("1", now=2040)
    assert len(r["still"]) == 1 and r["still"][0]["still_min"] >= 30
    assert abs(r["still"][0]["x"] - 4.0) < 0.05 and "يحتاج نظرة" in r["still_ar"][0]
    assert "مريض" not in r["still_ar"][0] and "ميت" not in r["still_ar"][0]   # a sign, never a diagnosis


def test_still_bird_is_found_through_camera_noise_and_misses():
    v = view()
    r = random.Random(7)
    for i in range(40):                          # 3 cm noise each way, and missed in 3 frames
        birds = spread(54, 500 + i)
        if i not in (5, 17, 18):
            birds.append([4.0 + r.gauss(0, 0.03), 5.0 + r.gauss(0, 0.03)])
        v.add("1", frame(i * 60.0, birds), now=5000.0 + i)
    st = v.reading("1", now=5040)["still"]
    assert len(st) == 1 and st[0]["still_min"] >= 30


def test_a_bird_gone_for_several_frames_starts_again():
    v = view()
    for i in range(40):                          # gone for 10 minutes: only 17 min since it came back
        birds = spread(54, 600 + i) + ([] if 12 <= i <= 21 else [[4.0, 5.0]])
        v.add("1", frame(i * 60.0, birds), now=6000.0 + i)
    assert v.reading("1", now=6040)["still"] == []


def test_moving_birds_are_never_flagged():
    v = view()
    for i in range(40):
        v.add("1", frame(i * 60.0, spread(55, 300 + i)), now=3000.0 + i)
    assert v.reading("1", now=3040)["still"] == []


def test_still_for_less_than_the_limit_is_not_flagged():
    v = view()
    for i in range(20):
        v.add("1", frame(i * 60.0, spread(54, 400 + i) + [[4.0, 5.0]]), now=4000.0 + i)
    assert v.reading("1", now=4020)["still"] == []


def test_a_restart_clears_old_frames():
    v = view()
    feed(v, lambda i: spread(55, i), t0=5000)
    v.add("1", frame(10.0, spread(55)), now=2000)
    assert v.reading("1", now=2000)["frames"] == 1


def test_a_spot_in_a_line_of_birds_is_not_flagged_but_counted():
    v = view()
    r = random.Random(9)
    for i in range(40):                          # a dense line against x = 3.0: birds take turns on its spots
        line = [[3.0 + r.gauss(0, 0.02), 4.5 + k * 0.12 + r.uniform(-0.05, 0.05)] for k in range(25)]
        v.add("1", frame(i * 60.0, spread(40, 700 + i) + line), now=7000.0 + i)
    rd = v.reading("1", now=7040)
    assert rd["still"] == [] and rd["still_unsure"] >= 1


def test_a_still_spot_at_the_edge_of_the_picture_is_unsure():
    v = view()
    for i in range(36):
        v.add("1", frame(i * 60.0, spread(54, 800 + i) + [[2.95, 6.0]]), now=8000.0 + i)
    rd = v.reading("1", now=8036)
    assert rd["still"] == [] and rd["still_unsure"] == 1


def test_bad_frames_are_ignored():
    v = view()
    assert not v.add("1", {"t": 1})
    assert not v.add("1", {"view": {"x0": 1, "y0": 1, "x1": 1, "y1": 2, "share": 0.1}})
    assert not v.add("1", {"view": {**BOX, "share": 0}})
    assert not v.add("1", {"view": BOX, "birds": [["a", 1]]})
    assert not v.enabled


def test_stale_when_frames_stop():
    v = view()
    feed(v, lambda i: spread(55, i))
    assert not v.reading("1", now=1010)["stale"] and v.reading("1", now=1500)["stale"]


def _gw():
    cfg = Config()
    cfg.sections, cfg.backup_dir, cfg.birds_per_section = ["1", "2"], "", 500

    class Bus(SimBus):
        def on_camera(self, h):
            self.cam = h

    gw = Gateway(cfg, bus=Bus(cfg.sections), notifier=ConsoleNotifier(), weather=FixedWeather(temp=20), db=DB(":memory:"))
    return gw


def test_api_off_until_frames_arrive_then_reads_them():
    gw = _gw()
    c = TestClient(create_api(gw))
    r = c.get("/camera").json()
    assert r["enabled"] is False and r["sections"]["1"]["frames"] == 0
    assert c.get("/camera/1/frame").status_code == 404
    for i in range(5):
        gw.bus.cam("1", frame(i * 60.0, huddle(130, i)))
    gw.bus.cam("9", frame(0, huddle(10)))        # an unknown section is ignored
    r = c.get("/camera").json()
    assert r["enabled"] and r["sections"]["1"]["sign"] == "cold" and "9" not in r["sections"]
    f = c.get("/camera/1/frame").json()
    assert len(f["birds"]) == 130 and f["stove"] == STOVE and "image" not in f
    assert c.get("/camera/7/frame").status_code == 404


# ---- step 3: the agent's tool and the monitor's camera check ----------------------------------

from flockguard.step_text import found_ar   # noqa: E402


def _feed_gw(gw, section, birds_fn, frames=5, t0=0.0):
    for i in range(frames):
        gw.bus.cam(section, frame(t0 + i * 60.0, birds_fn(i)))


def _normal(gw):
    t = gw.target_temp()
    gw.latest = lambda s: {"section": s, "temp": t, "rh": 60, "co2": 1200, "nh3": 8, "tank_l": 100, "ok": 1}


def test_tool_only_offered_once_frames_arrive():
    gw = _gw()
    names = lambda: [t["function"]["name"] for t in gw.tools.schemas]
    assert "get_flock_view" not in names()
    assert gw.tools.call("get_flock_view", {})["error"] == "this house has no camera"
    _feed_gw(gw, "1", lambda i: huddle(130, i))
    assert "get_flock_view" in names()
    r = gw.tools.call("get_flock_view", {})
    assert r["1"]["layout"] == "huddled" and r["1"]["sign"] == "cold" and r["1"]["confirmed_by_3_frames"]
    assert "no frames" in r["2"]["camera"] and "never" in r["how_to_use"]
    assert "stove is in view" in r["1"]["camera_sees"]
    assert gw.tools.call("get_flock_view", {"section": "7"})["error"] == "unknown section 7"
    assert found_ar("get_flock_view", {}, r).startswith("الكاميرا: القسم 1: متلاصقة (علامة برد)")


def test_a_still_bird_gets_one_worker_task_and_the_owner_is_told():
    gw = _gw()
    _normal(gw)
    sent = []
    gw.notifier.send = lambda text, to="owner": sent.append((to, text))
    for i in range(36):
        gw.bus.cam("2", frame(i * 60.0, spread(54, 900 + i) + [[4.0, 5.0]]))
    out = gw.check_camera()
    assert len(out) == 1 and out[0]["result"]["status"] in ("done", "assigned", "sent")
    assert gw.check_camera() == []                         # the same spot is not asked about again
    assert any("الكاميرا" in t and "القسم 2" in t for _, t in sent)
    rows = gw.db.conn.execute("SELECT device, section, value FROM actions").fetchall()
    assert [r[0] for r in rows] == ["worker_task"] and rows[0][1] == "2"
    task = json.loads(rows[0][2])
    assert "لم يتحرّك" in task and "ميت" not in task and "مريض" not in task
    assert any(e["kind"] == "camera_still" for e in gw.db.events(1))


def test_cold_sign_with_normal_sensors_asks_the_agent_once_an_hour():
    gw = _gw()
    _normal(gw)
    asked = []
    gw.run_goal = lambda goal, source="owner": asked.append((source, goal)) or {"answer": "ok"}
    _feed_gw(gw, "1", lambda i: huddle(130, i))
    gw.check_camera(now=1000.0)
    gw.check_camera(now=1500.0)                            # within the hour: not again
    assert len(asked) == 1 and asked[0][0] == "camera" and "huddled" in asked[0][1]
    gw.check_camera(now=1000.0 + 3700)
    assert len(asked) == 2


def test_cold_sign_while_the_sensors_read_cold_is_left_to_the_monitor():
    gw = _gw()
    t = gw.target_temp()
    gw.latest = lambda s: {"section": s, "temp": t - 4, "rh": 60, "co2": 1200, "nh3": 8, "tank_l": 100, "ok": 1}
    asked = []
    gw.run_goal = lambda goal, source="owner": asked.append(goal) or {}
    _feed_gw(gw, "1", lambda i: huddle(130, i))
    gw.check_camera()
    assert asked == []


def test_camera_waits_for_a_viewer_like_the_monitor():
    gw = _gw()
    _normal(gw)
    gw.cfg.agent_needs_viewer = True
    asked = []
    gw.run_goal = lambda goal, source="owner": asked.append(goal) or {}
    _feed_gw(gw, "1", lambda i: huddle(130, i))
    gw.check_camera()
    assert asked == []


def test_the_camera_never_moves_equipment_by_itself():
    gw = _gw()
    _normal(gw)
    gw.run_goal = lambda goal, source="owner": {"answer": "ok"}
    for i in range(36):
        birds = huddle(130, 950 + i) + [[3.5, 7.0]]
        gw.bus.cam("1", frame(i * 60.0, birds))
    gw.check_camera()
    devices = {r[0] for r in gw.db.conn.execute("SELECT device FROM actions").fetchall()}
    assert devices <= {"worker_task"}


# ---- section comparison: a thermometer that reads warm while the chicks leave ------------------------------
def doubt_view(occ, v=None):
    """Sections with birds seen as a share of the even count (500 birds: 55.5 in view), 20 frames a minute apart."""
    v = v or view()
    for i in range(20):
        for s, share in occ.items():
            v.add(s, frame(i * 60.0, spread(int(round(55.5 * share)), seed=i)), now=1000.0 + i * 60)
    return v


NOW, WIN = 1000.0 + 19 * 60, 20 * 60
TEMPS = {"1": 23.0, "2": 31.0, "3": 23.5}


def test_warm_reading_with_less_heat_and_chicks_gone_is_doubted():
    d = doubt_view({"1": 1.5, "2": 0.0, "3": 1.4}).sensor_doubt("2", NOW, WIN, TEMPS, {"1": 2, "2": 0, "3": 2})
    assert d and d["section"] == "2" and d["occupancy"] == 0 and d["neighbour_occupancy"] >= 1.4


def test_no_doubt_when_more_heat_explains_it_or_the_chicks_stay():
    v = doubt_view({"1": 1.5, "2": 0.0, "3": 1.4})
    assert v.sensor_doubt("2", NOW, WIN, TEMPS, {"1": 1, "2": 3, "3": 1}) is None                       # its stove is higher
    assert v.sensor_doubt("2", NOW, WIN, dict(TEMPS, **{"2": 24.0}), {"1": 2, "2": 0, "3": 2}) is None  # not 2 °C warmer
    v = doubt_view({"1": 1.0, "2": 0.9, "3": 1.0})
    assert v.sensor_doubt("2", NOW, WIN, TEMPS, {"1": 2, "2": 0, "3": 2}) is None                       # chicks still there
    assert view().sensor_doubt("2", NOW, WIN, TEMPS, {"1": 2, "2": 0, "3": 2}) is None                  # no frames
    v = doubt_view({"1": 1.5, "2": 0.0, "3": 1.4})                                                       # 22 Dec, live:
    assert v.sensor_doubt("2", NOW, WIN, {"1": 24.8, "2": 27.0, "3": 24.9}, {"1": 3, "2": 2, "3": 3}, target=26.7) is None
    assert v.sensor_doubt("2", NOW, WIN, TEMPS, {"1": 2, "2": 0, "3": 2}, target=26.7)                  # 31 °C: doubted


def test_check_camera_sends_one_thermometer_task():
    gw = _gw()
    gw.cfg.sections = ["1", "2", "3"]
    doubt_view({"1": 1.5, "2": 0.0, "3": 1.4}, gw.vision)
    gw.latest = lambda s: {"section": s, "temp": TEMPS[s], "rh": 60, "co2": 1200, "nh3": 8, "tank_l": 100, "ok": 1}
    gw.bus.device_state = lambda s: {"heater": {"1": 2, "2": 0, "3": 2}[s]}
    out = [o for o in gw.check_camera(NOW) if o.get("sensor_doubt")]
    assert [o["section"] for o in out] == ["2"]
    assert not [o for o in gw.check_camera(NOW + 60) if o.get("sensor_doubt")]          # not twice
    rows = gw.db.conn.execute("SELECT device, value FROM actions").fetchall()
    tasks = [json.loads(v) for d, v in rows if d == "worker_task"]
    assert len(tasks) == 1 and "ميزان حرارة يدوي" in tasks[0] and "القسم 2" in tasks[0]
    assert all(d == "worker_task" for d, _ in rows)                                          # never equipment
