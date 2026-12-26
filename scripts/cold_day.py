#!/usr/bin/env python3
"""A cold day with the reboiler: heat demand and electrical load both move.

    python scripts/cold_day.py [-j N] [--fidelity F] [--seed N]

The day is run as six parts of 4 h at the same time, each from a steady start at its
own hour, with instrument and load noise. NOP-03 trims frequency every 300 s. Outdoors
it is -15 C at 06:00 and -5 C at 15:00; the load is the design day of the solar study
(66 MW at 18:30 to 21:00). Fails (exit 1) on any trip, load shed or rejected action, or
heating pressure away from 0.6 MPa by more than 0.05. About a minute per part.
"""
from __future__ import annotations

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quiet_day import FIDELITIES, build_config  # noqa: E402
from solar_battery_sizing import LOAD_H  # noqa: E402

from hotwell.procedures import ProcedureRunner, load_procedures  # noqa: E402
from hotwell.scenario import Scenario  # noqa: E402
from hotwell.simulator import Simulator  # noqa: E402

OUTDOOR_H = ((0.0, -11.0), (6.0, -15.0), (15.0, -5.0), (24.0, -11.0))   # hour, C
PART_H = 4.0
STARTS_H = (0.0, 4.0, 8.0, 12.0, 16.0, 20.0)
WATCH = ("frequency", "drum_level", "drum_pressure", "fw_valve_pos", "firing_rate",
         "heating_pressure", "reboiler_level", "reboiler_valve_pos", "reboiler_steam_flow",
         "outdoor_temp")


def run_part(fidelity: str, start_h: float, seed: int = 42, hours: float = PART_H) -> dict:
    cfg = build_config(fidelity, True)
    cfg["reboiler"]["enabled"] = True
    load = tuple((float(h), float(m)) for h, m in LOAD_H)
    mw = float(np.interp(start_h, *zip(*load, strict=True)))
    sim = Simulator(cfg, scenario=Scenario(
        "cold_day", seed, mw, "islanded", (), hours * 3600.0, start_hour=start_h,
        daily_load=load, daily_outdoor=OUTDOOR_H))
    sim.initialize_steady_state(mw)
    runner = ProcedureRunner(load_procedures(options=sim.options))
    lo = dict.fromkeys(WATCH, np.inf)
    hi = dict.fromkeys(WATCH, -np.inf)
    alarms: dict[str, float] = {}
    q_lo, q_hi, shed = np.inf, 0.0, False
    for k in range(round(hours * 3600 / sim.dt)):
        if k and k % round(300 / sim.dt) == 0:
            runner.start("NOP-03", {}, sim.t)
        obs = sim.step(runner.tick(sim.last_obs, sim.loop_state(), sim.t) or None)
        for n in WATCH:
            lo[n], hi[n] = min(lo[n], obs.values[n]), max(hi[n], obs.values[n])
        q_lo, q_hi = min(q_lo, sim.last_aux.q_heat), max(q_hi, sim.last_aux.q_heat)
        for a, _ in obs.alarms:
            alarms[a] = alarms.get(a, 0.0) + sim.dt
        shed |= not sim.disc.nonvital_connected
        if obs.plant_dead or obs.envelope_exit:
            break
    return {"fidelity": fidelity, "start_h": start_h, "hours": sim.t / 3600, "lo": lo, "hi": hi,
            "q": (q_lo, q_hi), "alarms": alarms, "shed": shed,
            "complete": sim.t > hours * 3600 - 1, "first_out": list(sim.engine.first_out),
            "rejected": [(r.t, r.action, r.reason) for r in sim.rejected],
            "mass_drift": sim.audit().mass_drift_frac}


def part_ok(r: dict) -> bool:
    return (r["complete"] and not r["shed"] and not r["first_out"] and not r["rejected"]
            and r["lo"]["heating_pressure"] > 0.55e6 and r["hi"]["heating_pressure"] < 0.65e6
            and abs(r["mass_drift"]) < 1e-3)


def print_part(r: dict) -> None:
    print(f"{r['fidelity']} from {r['start_h']:.0f} h, ran {r['hours']:.2f} h: "
          f"{'ok' if part_ok(r) else 'FAILED'}; heat {r['q'][0] / 1e6:.2f} to "
          f"{r['q'][1] / 1e6:.2f} MW; mass drift {r['mass_drift']:.1e}; first out "
          f"{r['first_out']}; rejected {r['rejected']}; alarms [s] "
          f"{ {a: round(s) for a, s in r['alarms'].items()} }")
    print("   " + "; ".join(f"{n} {r['lo'][n]:.4g}..{r['hi'][n]:.4g}" for n in WATCH), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-j", type=int, default=6)
    ap.add_argument("--fidelity", choices=sorted(FIDELITIES))
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    ok = True
    with ProcessPoolExecutor(a.j) as pool:
        jobs = [pool.submit(run_part, f, h, a.seed)
                for f in ([a.fidelity] if a.fidelity else sorted(FIDELITIES)) for h in STARTS_H]
        for j in jobs:
            print_part(j.result())
            ok &= part_ok(j.result())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
