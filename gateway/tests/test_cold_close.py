"""Closing the windows when a section is cold and its air is good (23 Dec). On the server the agent opened them for
ammonia, reached its daily run cap, and nobody closed them: 18.5 °C with the target at 24.4 °C and the stoves at 3."""
import time

import pytest

from flockguard import reference as ref

from test_gateway import make_gw


def _gw(window=50, outside=13.0, age=14):
    gw = make_gw(age=age)
    gw.weather.now = lambda: {"temp": outside, "wind_kmh": 12, "rain_mm": 0}
    gw.bus.send_command("1", "heater", 1)
    gw.bus.send_command("1", "curtain", window)
    gw.bus.commands.clear()
    return gw


def _reading(gw, below, **kw):
    gw.db.add_reading("1", {"temp": gw.target_temp() - below, "rh": 40, "co2": 500, "nh3": 4, "tank_l": 10,
                            "ok": True, **kw})


def _windows(gw):
    return [c["value"] for c in gw.bus.commands if c["device"] == "curtain"]


def test_cold_with_good_air_closes_in_small_steps_down_to_the_minimum():
    gw = _gw(window=50)
    gw.cfg.time_scale = 1e6                      # every wait is over at once
    _reading(gw, 3)
    for _ in range(5):
        gw.close_step("1")
        time.sleep(0.01)
    assert _windows(gw) == [30, 10, 5]           # then it stays at the minimum
    ev = gw.db.events(kind="window_close")
    acts = [a for a in gw.db.actions() if a["device"] == "curtain" and a["category"] is not None]
    assert len(ev) == 3 and acts and all(a["category"] == "A" for a in acts)


def test_waits_for_the_last_window_change_to_act():
    gw = _gw()
    _reading(gw, 3)
    gw.close_step("1"); gw.close_step("1")
    assert _windows(gw) == [30]


@pytest.mark.parametrize("below,kw", [
    (ref.TEMP_BAND - 0.1, {}),                   # still inside the normal band
    (-2, {}),                                    # warm
    (3, {"nh3": 16}), (3, {"nh3": 30}),          # ammonia near or over its limit: the ventilation is needed
    (3, {"co2": 3200}),
    (3, {"nh3": None}), (3, {"co2": None}),      # unknown air
    (3, {"ok": False}),                          # sensor fault
])
def test_leaves_the_windows_alone(below, kw):
    gw = _gw()
    _reading(gw, below, **kw)
    assert gw.close_step("1") is None and _windows(gw) == []


def test_not_when_outside_is_warmer_or_the_switch_is_off():
    gw = _gw(outside=30.0)
    _reading(gw, 3)
    assert gw.close_step("1") is None
    gw = _gw()
    gw.cfg.cold_close = False
    _reading(gw, 3)
    assert gw.close_step("1") is None


def test_not_when_the_worker_moves_the_windows_by_hand():
    gw = _gw()
    gw.profile["windows"]["mode"] = "manual"
    _reading(gw, 3)
    assert gw.close_step("1") is None


def test_no_retry_when_the_windows_do_not_answer():
    gw = _gw()
    _reading(gw, 3)
    aid = gw.db.add_action({"section": "1", "device": "curtain", "value": 30, "reason": "test"}, "A", "device_refused")
    with gw.db.conn:
        gw.db.conn.execute("UPDATE actions SET ts = ? WHERE id = ?", (time.time() - 1200, aid))   # 20 minutes ago
    assert gw.close_step("1") is None


def test_the_monitor_closes_them_without_an_agent():
    gw = _gw()
    gw.agent = None                              # no model, or its run cap is reached
    gw.bus.tick = lambda *_: None                # the mock house would write its own reading
    _reading(gw, 4)
    gw.monitor_once()
    assert _windows(gw) == [30]
