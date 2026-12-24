#!/usr/bin/env python3
"""The plant with solar field and battery.

    python scripts/solar_day.py loss [-j N]          # under a minute
    python scripts/solar_day.py day [--fidelity F] [--seed N] [--until-h H]
           [--plan 0:45,16:50,18:55,22:48] [--start-charge C] [--clouds D] [--plot FILE.png]

loss: the battery is disconnected suddenly while the generator holds 52 MW (less if
  the load would pass the 66 MW design peak), at several battery powers, in both
  drum models. The operator does nothing.
day: 24 h of the design load with noise, random clouds and one large scripted
  cloud at 13:00. The operator follows an hourly plan made at midnight from the
  expected load and sun, with NOP-05 each hour, and NOP-03 trims frequency every
  300 s. Fails (exit 1) on any trip, load shed
  or rejected action. --plan replaces the operator's plan: generator MW from each
  hour on. Takes 5 to 6 minutes.
"""
from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quiet_day import FIDELITIES, build_config  # noqa: E402
from solar_battery_sizing import LOAD_H, MINUTES, clear_sky, shift  # noqa: E402

from hotwell.procedures import ProcedureRunner, load_procedures  # noqa: E402
from hotwell.scenario import Scenario, ScenarioEvent  # noqa: E402
from hotwell.simulator import Simulator  # noqa: E402

PLAN_ENERGY_MWH = 50.0      # of the 64 usable: a margin for the clouds
PLAN_SUN = 0.8              # expected share of the clear-sky energy
LOSS_MW = (6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 20.0)


def config(fidelity: str, noise: bool, cloud_depth: float) -> dict:
    cfg = build_config(fidelity, noise)
    cfg["solar"]["enabled"] = cfg["battery"]["enabled"] = True
    cfg["solar"]["random_clouds"]["depth"] = cloud_depth
    return cfg


def make_plan(cfg: dict) -> tuple[np.ndarray, float]:
    """(generator target for each hour [MW], battery charge at midnight)."""
    load = np.interp(MINUTES, *zip(*LOAD_H, strict=True))
    net = load - PLAN_SUN * cfg["solar"]["p_rated"] / 1e6 * clear_sky(MINUTES)
    b = cfg["battery"]
    gen, _ = shift(net, b["p_max"] / 1e6, PLAN_ENERGY_MWH)
    target = gen.reshape(24, 60).mean(axis=1)
    p = net - np.repeat(target, 60)                       # battery, + = discharge
    e = -np.cumsum(np.where(p > 0, p / b["efficiency"], p * b["efficiency"])) / 60.0
    mid = 0.5 * (b["charge_min"] + b["charge_max"])
    return target, mid - 0.5 * (e.min() + e.max()) / b["energy_mwh"]


def run_day(fidelity: str = "two_state_1e", seed: int = 42, until_h: float = 24.0,
            progress: bool = False, plan: list[tuple[float, float]] | None = None,
            start_charge: float | None = None, clouds: float = 0.6) -> dict:
    cfg = config(fidelity, True, clouds)
    hourly, charge = make_plan(cfg)
    cfg["battery"]["charge_init"] = charge if start_charge is None else start_charge
    plan = plan or [(h, float(mw)) for h, mw in enumerate(hourly)]
    starts = {round(h * 3600 / 0.05): round(mw, 1) for h, mw in plan}
    cloud = ScenarioEvent(13 * 3600.0, "cloud", {"depth": 0.9, "ramp_s": 60.0,
                                                 "duration_s": 1800.0})
    sc = Scenario("solar_day", seed, float(LOAD_H[0][1]), "islanded", (cloud,), 86400.0,
                  daily_load=tuple((float(h), float(m)) for h, m in LOAD_H))
    sim = Simulator(cfg, scenario=sc)
    sim.initialize_steady_state(sc.load_mw)
    runner = ProcedureRunner(load_procedures(options=sim.options))
    names = ("frequency", "drum_level", "drum_pressure", "hotwell_level", "mw_out",
             "battery_power", "battery_charge", "solar_power", "bus_load")
    lo, hi = dict.fromkeys(names, np.inf), dict.fromkeys(names, -np.inf)
    alarms: dict[str, float] = {}
    shed = False
    wall = time.perf_counter()
    end = round(until_h * 3600 / sim.dt)
    target, rows, trace = float("nan"), [], []
    for k in range(end):
        if k in starts:
            target = starts[k]
            runner.start("NOP-05", {"target_mw": target}, sim.t)
        elif k % round(300 / sim.dt) == 0:
            runner.start("NOP-03", {}, sim.t)
        act = runner.tick(sim.last_obs, sim.loop_state(), sim.t)
        obs = sim.step(act or None)
        v = obs.values
        for n in names:
            lo[n], hi[n] = min(lo[n], v[n]), max(hi[n], v[n])
        for a, _ in obs.alarms:
            alarms[a] = alarms.get(a, 0.0) + sim.dt
        shed |= not sim.disc.nonvital_connected
        if obs.plant_dead or obs.envelope_exit:
            break
        if k % round(10 / sim.dt) == 0:
            trace.append((sim.t / 3600, target, *(v[n] for n in names)))
        if (k + 1) % round(3600 / sim.dt) == 0:
            rows.append((sim.t / 3600, target, *(v[n] for n in names)))
            if progress:
                print(f"{sim.t / 3600:5.1f} h  plan {target:5.1f}  gen "
                      f"{v['mw_out'] / 1e6:5.1f}  load {v['bus_load'] / 1e6:5.1f}  solar "
                      f"{v['solar_power'] / 1e6:5.1f}  battery {v['battery_power'] / 1e6:+6.1f} MW"
                      f"  charge {v['battery_charge']:.2f}  f {v['frequency']:.2f} Hz  "
                      f"wall {time.perf_counter() - wall:.0f} s", flush=True)
    return {"fidelity": fidelity, "t_end": sim.t, "lo": lo, "hi": hi, "alarms": alarms,
            "shed": shed, "tripped": sim.disc.mft or sim.disc.turbine_trip,
            "first_out": list(sim.engine.first_out), "rows": rows,
            "trace": dict(zip(("hour", "target", *names), np.array(trace).T, strict=True)),
            "rejected": [(r.t, r.action, r.reason) for r in sim.rejected],
            "mass_drift": sim.audit().mass_drift_frac}


def print_day(r: dict) -> None:
    print(f"{r['fidelity']}: ran to {r['t_end'] / 3600:.2f} h, tripped {r['tripped']}, "
          f"shed {r['shed']}, rejected {len(r['rejected'])}, mass drift {r['mass_drift']:.1e}")
    for n in r["lo"]:
        print(f"  {n:<15} {r['lo'][n]:12.4g} to {r['hi'][n]:.4g}")
    print("  alarms [s]:", {a: round(s) for a, s in r["alarms"].items()} or "none")


def plot_day(r: dict, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from run_scenario import C1, C2, C3, C4, INK, INK_2, SURFACE, _end_labels, _refline, _style

    tr, h = r["trace"], r["trace"]["hour"]
    fig, ax = plt.subplots(4, 1, figsize=(10, 11), sharex=True,
                           gridspec_kw={"height_ratios": [3, 1.3, 1.3, 1.3]})
    ends = []
    for name, color, label in (("bus_load", C1, "load"), ("mw_out", C2, "generator"),
                               ("solar_power", C4, "solar"), ("battery_power", C3, "battery")):
        ax[0].plot(h, tr[name] / 1e6, color=color, lw=1.6, label=label)
        ends.append((label, tr[name][-1] / 1e6))
    ax[0].plot(h, tr["target"], color=INK_2, lw=1.0, ls="--", label="generator target",
               drawstyle="steps-post")
    ax[0].axhline(0.0, color=INK_2, lw=0.7)
    _style(ax[0], "power [MW]")
    _end_labels(ax[0], h[-1], ends)
    ax[0].legend(ncols=5, loc="lower center", bbox_to_anchor=(0.5, 1.0), frameon=False,
                 fontsize=8, labelcolor=INK)
    ax[0].set_title("One day with solar field and battery (battery: + discharging, "
                    "- charging)", color=INK, pad=24)
    for a, name, scale, ylabel, refs in (
            (ax[1], "battery_charge", 100.0, "battery charge [%]",
             ((10, "empty"), (90, "full"))),
            (ax[2], "frequency", 1.0, "frequency [Hz]",
             ((59.5, "low alarm"), (60.5, "high alarm"))),
            (ax[3], "drum_level", 1e3, "drum level [mm]",
             ((-150, "low alarm"), (150, "high alarm")))):
        a.plot(h, tr[name] * scale, color=C1, lw=1.4)
        for y, lab in refs:
            _refline(a, y, lab)
        _style(a, ylabel)
    ax[1].set_ylim(0, 100)
    ax[3].set_xlabel("clock time [h]", color=INK)
    ax[3].set_xlim(0, h[-1])
    ax[3].set_xticks(np.arange(0, h[-1] + 0.1, 2 if h[-1] > 6 else 0.5))
    fig.patch.set_facecolor(SURFACE)
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def _plan(text: str) -> list[tuple[float, float]]:
    out = sorted(tuple(float(x) for x in part.split(":")) for part in text.split(","))
    if out[0][0] != 0.0 or not all(0 <= h < 24 and 0 <= mw <= 75 for h, mw in out):
        raise argparse.ArgumentTypeError("need hour:MW pairs, starting with 0:MW")
    return out


def day_ok(r: dict) -> bool:
    return (r["t_end"] >= 86400.0 - 0.1 and not r["tripped"] and not r["shed"]
            and not r["rejected"] and abs(r["mass_drift"]) < 1e-3)


def loss_case(case) -> tuple:
    fidelity, p_mw = case
    gen = min(52.0, 66.0 - p_mw)
    load = gen + p_mw
    sim = Simulator(config(fidelity, False, 0.0), seed=0)
    sim.initialize_steady_state(load)
    # the operator moves the governor along with the target, 0.1 MW each second
    sim.step({"battery.gen_target_mw": gen})
    ref = load
    while sim.t < 900.0:
        act = None
        if sim.tick % 20 == 0 and ref != gen:
            ref += max(-0.1, min(0.1, gen - ref))
            act = {"governor.load_ref_mw": ref}
        sim.step(act)
    assert not sim.engine.first_out and sim.disc.nonvital_connected, (case, "before the loss")
    p0 = sim.battery.power / 1e6
    sim.step({"battery.connect": False})
    f, pr = [], []
    while sim.t < 1200.0 and not sim.last_obs.plant_dead:
        v = sim.step().values
        f.append(v["frequency"])
        pr.append(v["drum_pressure"] / 1e6)
    return (fidelity, gen, p0, min(f), max(f), max(pr), not sim.disc.nonvital_connected,
            sim.engine.first_out[0][1] if sim.engine.first_out else "-")


def loss(jobs: int) -> None:
    print(f"{'model':<15} {'gen MW':>6} {'battery MW':>10} {'f min':>6} {'f max':>6} "
          f"{'P max':>6}  shed   trip")
    cases = [(m, s * p) for m in FIDELITIES for s in (1, -1) for p in LOSS_MW]
    with ProcessPoolExecutor(jobs) as ex:
        for r in ex.map(loss_case, cases):
            print(f"{r[0]:<15} {r[1]:6.0f} {r[2]:+10.1f} {r[3]:6.2f} {r[4]:6.2f} {r[5]:6.2f}  "
                  f"{'yes' if r[6] else 'no':<5}  {r[7]}", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", choices=("loss", "day"))
    ap.add_argument("--fidelity", choices=sorted(FIDELITIES), default="two_state_1e")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--until-h", type=float, default=24.0)
    ap.add_argument("--plan", type=_plan, metavar="H:MW,...")
    ap.add_argument("--start-charge", type=float, metavar="C", help="0.1 to 0.9")
    ap.add_argument("--clouds", type=float, default=0.6, metavar="D",
                    help="light lost under full random cloud, 0 to 1 (default 0.6)")
    ap.add_argument("--plot", type=Path, metavar="FILE.png")
    ap.add_argument("-j", type=int, default=8)
    a = ap.parse_args()
    if a.part == "loss":
        loss(a.j)
    else:
        res = run_day(a.fidelity, a.seed, a.until_h, progress=True, plan=a.plan,
                      start_charge=a.start_charge, clouds=a.clouds)
        print_day(res)
        if a.plot:
            plot_day(res, a.plot)
            print(f"plot: {a.plot}")
        sys.exit(0 if day_ok(res) else 1)
