"""Step 1 check: run the physics alone (no MQTT, no agent) and confirm that every
device moves the air in the right direction (test case 8 of the first simulation experiment).

    python run_offline.py            # checks + plots into out/
    python run_offline.py --minutes 60

Each experiment starts from the same settled house, applies one command, and is
compared with an identical house where nothing was done.
"""
from __future__ import annotations

import argparse
import copy
import tomllib
from pathlib import Path

import numpy as np

from physics import Barn, target_temp

HERE = Path(__file__).parent
OUT = HERE / "out"


def load_config(path: Path = HERE / "config.toml") -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def run(barn: Barn, minutes: float, every_s: float = 30.0) -> list[dict]:
    rows = [barn.summary()]
    for _ in range(int(minutes * 60 / every_s)):
        barn.step(every_s)
        rows.append(barn.summary())
    return rows


def at_minute(rows, minute):
    t0 = rows[0]["t_min"]
    return min(rows, key=lambda r: abs(r["t_min"] - t0 - minute))


EXPERIMENTS = [
    # name, label, setup(barn)
    ("baseline", "nothing", lambda b: None),
    ("fan", "fan 80 %", lambda b: b.act.command("fan", 80)),
    ("curtain", "curtain 100 %", lambda b: b.act.command("curtain", 100)),
    ("heater", "heater on", lambda b: b.act.command("heater", 1)),
    ("mist", "mist 120 s", lambda b: b.act.command("mist", 120, rh=float(b.rh.mean()))),
    ("wet_spot", "wet litter spot", lambda b: setattr(b, "wet_spot", True)),
]


def main():
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--warmup", type=float, default=120, help="minutes to settle first")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)

    cfg = load_config()
    barn = Barn(cfg)
    print(f"grid {barn.nx}x{barn.ny} cells, target {target_temp(cfg['flock']['age_days']):.1f} °C, "
          f"outside {cfg['outside']['temp_c']} °C")
    run(barn, args.warmup, every_s=60)
    s = barn.summary()
    print(f"after {args.warmup:.0f} min warm-up: T {s['temp']:.1f} °C, RH {s['rh']:.0f} %, "
          f"CO2 {s['co2']:.0f} ppm, NH3 {s['nh3']:.1f} ppm, airflow {s['airflow_m3s']:.2f} m3/s")

    results = {}
    snaps = {}
    for name, label, setup in EXPERIMENTS:
        b = copy.deepcopy(barn)
        b.time_s = 0.0
        setup(b)
        results[name] = run(b, args.minutes)
        snaps[name] = b

    base = results["baseline"]
    end = args.minutes

    def d(name, key, minute=end):
        return at_minute(results[name], minute)[key] - at_minute(base, minute)[key]

    checks = [
        ("fan lowers CO2", d("fan", "co2") < 0, f"{d('fan', 'co2'):+.0f} ppm"),
        ("fan lowers NH3", d("fan", "nh3") < 0, f"{d('fan', 'nh3'):+.1f} ppm"),
        ("fan cools (outside is cooler)", d("fan", "temp") < 0, f"{d('fan', 'temp'):+.2f} °C"),
        ("curtain lowers CO2", d("curtain", "co2") < 0, f"{d('curtain', 'co2'):+.0f} ppm"),
        ("curtain cools", d("curtain", "temp") < 0, f"{d('curtain', 'temp'):+.2f} °C"),
        ("heater warms", d("heater", "temp") > 0, f"{d('heater', 'temp'):+.2f} °C"),
        ("direct-fired heater adds CO2", d("heater", "co2") > 0, f"{d('heater', 'co2'):+.0f} ppm"),
        ("mist cools (end of cycle)", d("mist", "temp", 2) < 0, f"{d('mist', 'temp', 2):+.2f} °C at 2 min"),
        ("mist adds humidity", d("mist", "rh", 2) > 0, f"{d('mist', 'rh', 2):+.1f} % at 2 min"),
        ("wet spot raises peak NH3", d("wet_spot", "nh3_max") > 0, f"{d('wet_spot', 'nh3_max'):+.1f} ppm"),
    ]

    # spatial check: the wet spot is felt near it, much less across the house
    ws = snaps["wet_spot"]
    near = ws.at(*cfg["litter"]["wet_spot_xy"])["nh3"]
    far = ws.at(1.0, 5.0)["nh3"]
    checks.append(("NH3 higher at the wet spot than far away", near > far + 1, f"{near:.1f} vs {far:.1f} ppm"))

    # safety layer: no misting at 80 % RH or more
    wet = copy.deepcopy(barn)
    ack = wet.act.command("mist", 60, rh=85.0)
    checks.append(("mist refused at RH 85 %", ack["status"] == "refused", ack.get("reason", "")))

    # a stuck curtain is acknowledged but does not move
    stuck = copy.deepcopy(barn)
    stuck.act.faults["curtain"] = "stuck"
    stuck.act.command("curtain", 100)
    stuck.step(120)
    checks.append(("stuck curtain stays put", stuck.act.actual["curtain"] < 1, f"{stuck.act.actual['curtain']:.0f} %"))

    print(f"\nchanges vs doing nothing after {end:.0f} min:")
    ok_all = True
    for name, ok, detail in checks:
        ok_all &= bool(ok)
        print(f"  [{'PASS' if ok else 'FAIL'}] {name:42s} {detail}")

    plot_series(results, end)
    plot_maps(snaps["fan"], "fan 80 % + curtain closed", OUT / "map_fan.png")
    plot_maps(snaps["wet_spot"], "wet litter spot, fan 10 %", OUT / "map_wet_spot.png")
    plot_maps(snaps["heater"], "heater on", OUT / "map_heater.png")
    print(f"\nplots in {OUT}")
    raise SystemExit(0 if ok_all else 1)


def _plt():
    """matplotlib only for the plots, so node.py and mockup_node.py run without it."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def plot_series(results, minutes):
    plt = _plt()
    keys = [("temp", "temperature (°C)"), ("rh", "humidity (%)"), ("co2", "CO2 (ppm)"), ("nh3", "NH3 (ppm)")]
    fig, axes = plt.subplots(2, 2, figsize=(12, 7), sharex=True)
    for ax, (k, title) in zip(axes.ravel(), keys):
        for name, label, _ in EXPERIMENTS:
            rows = results[name]
            t = [r["t_min"] - rows[0]["t_min"] for r in rows]
            ax.plot(t, [r[k] for r in rows], label=label, lw=2 if name == "baseline" else 1.4,
                    color="#888" if name == "baseline" else None)
        ax.set_title(title + "  (house average)")
        ax.grid(alpha=0.3)
    axes[1, 0].set_xlabel("minutes")
    axes[1, 1].set_xlabel("minutes")
    axes[0, 0].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / "devices_effect.png", dpi=110)
    plt.close(fig)


def plot_maps(barn: Barn, title: str, path: Path):
    plt = _plt()
    f = barn.fields()
    u, v = barn.velocity()
    ext = [0, barn.nx * barn.dx, 0, barn.ny * barn.dx]
    fig, axes = plt.subplots(2, 2, figsize=(12, 6.5))
    specs = [("temp", "temperature °C", "coolwarm"), ("rh", "humidity %", "Blues"),
             ("co2", "CO2 ppm", "Greys"), ("nh3", "NH3 ppm", "YlOrBr")]
    for ax, (k, label, cmap) in zip(axes.ravel(), specs):
        im = ax.imshow(f[k], origin="lower", extent=ext, cmap=cmap, aspect="equal")
        fig.colorbar(im, ax=ax, shrink=0.85, label=label)
        ax.quiver(barn.X[::2, ::2], barn.Y[::2, ::2], u[::2, ::2], v[::2, ::2],
                  color="k", alpha=0.45, scale=None)
        ax.set_title(label)
        ax.set_xticks([])
        ax.set_yticks([])
    fig.suptitle(f"{title} — after {barn.time_s / 60:.0f} min (fans on the right, curtains top and bottom)")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


if __name__ == "__main__":
    main()
