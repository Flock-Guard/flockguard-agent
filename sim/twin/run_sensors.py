"""Step 2 check: sensors report what is at their spot, late and noisy, as real ones do.

    python run_sensors.py        # checks + plots into out/

Checks:
  * tracking: a reading follows the true value at its cell, with the right delay
  * noise: the scatter around the true value matches the sensor type
  * placement: a sensor near a wet litter spot sees ammonia that one elsewhere misses
  * faults: dead sensor -> null + ok:false for the gateway; stuck; drift
  * the gateway message has exactly the contract's keys
"""
from __future__ import annotations

import copy
import statistics
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from physics import Barn
from run_offline import OUT, load_config, run
from sensors import SensorSet

GATEWAY_KEYS = {"temp", "rh", "co2", "nh3", "tank_l", "ok"}


def simulate(barn, sensors, minutes, every_s=5.0, watch=()):
    """Step physics + sensors together; record true values and readings at watched sensors."""
    rows = []
    for _ in range(int(minutes * 60 / every_s)):
        barn.step(every_s)
        sensors.step(every_s)
        reads = sensors.read_all()
        row = {"t": barn.time_s / 60}
        for sid in watch:
            s = sensors.get(sid)
            true = barn.at(s.x, s.y)
            for m in s.measures:
                row[f"{sid}.{m}.true"] = true[m]
                row[f"{sid}.{m}.read"] = reads[sid][m] if reads[sid] else None
                row[f"{sid}.{m}.elem"] = s.lagged[m]       # lagged value before noise
        rows.append(row)
    return rows


def first_cross(rows, key, level, below=False):
    for r in rows:
        v = r[key]
        if v is not None and ((v <= level) if below else (v >= level)):
            return r["t"]
    return None


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    OUT.mkdir(exist_ok=True)
    cfg = load_config()
    base = Barn(cfg)
    run(base, 120, every_s=60)          # settle
    base.time_s = 0.0
    checks = []

    # 1) tracking: fan to 80 %, CO2 drops fast; the sensors trail behind ----------
    b = copy.deepcopy(base)
    ss = SensorSet(cfg, b)
    b.act.command("fan", 80)
    rows = simulate(b, ss, 15, watch=("T1", "C1", "A1"))
    t_true = first_cross(rows, "C1.co2.true", 800, below=True)
    t_read = first_cross(rows, "C1.co2.elem", 800, below=True)
    lag_s = (t_read - t_true) * 60 if t_true is not None and t_read is not None else None
    checks.append(("CO2 reading lags the true value (20–240 s)", lag_s is not None and 20 <= lag_s <= 240,
                   f"true at {t_true:.1f} min, sensor at {t_read:.1f} min → {lag_s:.0f} s"
                   if lag_s is not None else "never crossed"))
    t_true = first_cross(rows, "A1.nh3.true", 4, below=True)
    t_read = first_cross(rows, "A1.nh3.elem", 4, below=True)
    lag_nh3 = (t_read - t_true) * 60 if t_true is not None and t_read is not None else None
    checks.append(("NH3 sensor lags more than CO2 (slower cell)", lag_nh3 is not None and lag_s is not None and lag_nh3 > lag_s,
                   f"{lag_nh3:.0f} s vs {lag_s:.0f} s" if lag_nh3 is not None else "never crossed"))
    plot_tracking(rows)

    # 2) noise in steady state ----------------------------------------------------
    b = copy.deepcopy(base)
    ss = SensorSet(cfg, b)
    rows = simulate(b, ss, 60, every_s=60, watch=("T1", "C1", "A1"))[5:]
    for key, lo, hi, unit in (("T1.temp", 0.1, 0.4, "°C"), ("T1.rh", 0.5, 2.0, "%"),
                              ("C1.co2", 20, 80, "ppm"), ("A1.nh3", 0.5, 2.0, "ppm")):
        err = [r[f"{key}.read"] - r[f"{key}.true"] for r in rows]
        sd = statistics.pstdev(err)
        checks.append((f"{key} noise (sd {lo}–{hi} {unit})", lo <= sd <= hi, f"sd {sd:.2f} {unit}"))

    # 3) placement: wet litter spot -------------------------------------------------
    b = copy.deepcopy(base)
    b.wet_spot = True
    ss = SensorSet(cfg, b)
    wx, wy = cfg["litter"]["wet_spot_xy"]
    ss.add("A_near", "nh3_ec", wx, wy, seed=11)
    ss.add("A_far", "nh3_ec", 2.0, 5.0, seed=12)
    rows = simulate(b, ss, 45, every_s=10, watch=("A1", "A_near", "A_far"))
    end = rows[-1]
    near, mid, far = end["A_near.nh3.read"], end["A1.nh3.read"], end["A_far.nh3.read"]
    checks.append(("sensor at the wet spot reads far more NH3", near > mid + 5 and near > far + 5,
                   f"near {near:.1f}, centre {mid:.1f}, far {far:.1f} ppm"))
    t_near = first_cross(rows, "A_near.nh3.read", 15)
    t_mid = first_cross(rows, "A1.nh3.read", 15)
    checks.append(("only the near sensor crosses 15 ppm", t_near is not None and t_mid is None,
                   f"near at {t_near:.0f} min, centre {'never' if t_mid is None else f'{t_mid:.0f} min'}"
                   if t_near is not None else "near never crossed"))
    gw = ss.gateway_reading()
    checks.append(("gateway gets the worst NH3 (max of 3)", abs(gw["nh3"] - max(near, mid, far)) < 3,
                   f"gateway nh3 {gw['nh3']}"))
    plot_placement(b, ss, rows)

    # 4) faults ---------------------------------------------------------------------
    b = copy.deepcopy(base)
    ss = SensorSet(cfg, b)
    ss.get("A1").fault = "dead"
    gw = ss.gateway_reading()
    checks.append(("dead NH3 sensor → nh3 null, ok false", gw["nh3"] is None and gw["ok"] is False,
                   f"nh3={gw['nh3']}, ok={gw['ok']}"))
    checks.append(("gateway message keys match the contract", set(gw) == GATEWAY_KEYS, ", ".join(sorted(gw))))

    b = copy.deepcopy(base)
    ss = SensorSet(cfg, b)
    ss.read_all()
    ss.get("T1").fault = "stuck"
    frozen = ss.get("T1").read()["temp"]
    b.act.command("heater", 1)
    simulate(b, ss, 20, every_s=10)
    now_true = b.at(6.0, 3.0)["temp"]
    now_read = ss.get("T1").read()["temp"]
    checks.append(("stuck sensor keeps its old value while the house warms",
                   now_read == frozen and now_true > frozen + 2,
                   f"reads {now_read}, true {now_true:.1f} °C"))

    b = copy.deepcopy(base)
    ss = SensorSet(cfg, b)
    ss.get("C1").drift_per_h["co2"] = 50.0
    simulate(b, ss, 120, every_s=60)
    off = ss.get("C1").offset["co2"]
    checks.append(("CO2 drift 50 ppm/h → +100 ppm after 2 h", 95 <= off <= 105, f"offset {off:.0f} ppm"))

    print("sensor checks:")
    ok_all = True
    for name, ok, detail in checks:
        ok_all &= bool(ok)
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:52s} {detail}")
    print(f"\nexample gateway message: {SensorSet(cfg, copy.deepcopy(base)).gateway_reading()}")
    print(f"plots in {OUT}")
    raise SystemExit(0 if ok_all else 1)


def plot_tracking(rows):
    specs = [("T1.temp", "temperature °C (DHT22)"), ("T1.rh", "humidity % (DHT22)"),
             ("C1.co2", "CO2 ppm (SCD41)"), ("A1.nh3", "NH3 ppm (electrochemical)")]
    t = [r["t"] for r in rows]
    fig, axes = plt.subplots(2, 2, figsize=(12, 7), sharex=True)
    for ax, (k, title) in zip(axes.ravel(), specs):
        ax.plot(t, [r[f"{k}.true"] for r in rows], color="#222", lw=2, label="true value at the sensor")
        ax.plot(t, [r[f"{k}.read"] for r in rows], color="#d9480f", lw=1, label="sensor reading")
        ax.set_title(title)
        ax.grid(alpha=0.3)
    axes[0, 0].legend(fontsize=8)
    for ax in axes[1]:
        ax.set_xlabel("minutes after fan → 80 %")
    fig.suptitle("Sensors follow the air with a delay and noise (node in the middle of the section)")
    fig.tight_layout()
    fig.savefig(OUT / "sensors_tracking.png", dpi=110)
    plt.close(fig)


def plot_placement(barn, ss, rows):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 4.6), gridspec_kw={"width_ratios": [1.25, 1]})
    ext = [0, barn.nx * barn.dx, 0, barn.ny * barn.dx]
    im = ax1.imshow(barn.nh3, origin="lower", extent=ext, cmap="YlOrBr", aspect="equal")
    fig.colorbar(im, ax=ax1, shrink=0.8, label="true NH3 ppm")
    u, v = barn.velocity()
    ax1.quiver(barn.X[::2, ::2], barn.Y[::2, ::2], u[::2, ::2], v[::2, ::2], color="k", alpha=0.35)
    colors = {"A1": "#1971c2", "A_near": "#c92a2a", "A_far": "#2f9e44"}
    for sid, col in colors.items():
        s = ss.get(sid)
        ax1.plot(s.x, s.y, "o", ms=11, mfc=col, mec="white", mew=2)
        ax1.annotate(sid, (s.x, s.y), xytext=(7, 7), textcoords="offset points", color=col, weight="bold")
    ax1.set_title("wet litter spot after 45 min (fans on the right)")
    ax1.set_xticks([])
    ax1.set_yticks([])
    t = [r["t"] for r in rows]
    for sid, col in colors.items():
        ax2.plot(t, [r[f"{sid}.nh3.read"] for r in rows], color=col, label=sid)
    ax2.axhline(20, color="#c92a2a", ls="--", lw=1, label="gateway limit 20 ppm")
    ax2.axhline(15, color="#888", ls=":", lw=1, label="15 ppm")
    ax2.set_xlabel("minutes after the spot got wet")
    ax2.set_ylabel("NH3 reading, ppm")
    ax2.grid(alpha=0.3)
    ax2.legend(fontsize=8)
    ax2.set_title("what each sensor reports")
    fig.tight_layout()
    fig.savefig(OUT / "sensors_placement.png", dpi=110)
    plt.close(fig)


if __name__ == "__main__":
    main()
