#!/usr/bin/env python3
"""Compare the drum-level transmitter reading the froth level with it reading the
collapsed level (`sensors.drum_level_reads`), Astrom-Bell + three-element control.

Cases, each with and without the economizer:
- steady states at 36 / 45 / 60 / 66 MW: froth and collapsed level after initialisation;
- load steps from 60 MW (+6 MW and -24 MW, unramped), 300 s;
- load cycle 66 -> 36 -> 66 MW (5-minute ramps, 40-minute hold), as test_hotwell_band;
- loss of feed at 60 MW: level loop to manual, feed valve shut, 200 s.

Prints, per case, the extremes of both levels, the hotwell range and makeup, and the
first-out trips. Usage: python scripts/drum_level_reads.py [--quick]
"""
from __future__ import annotations

import argparse
import sys
import time

from hotwell.plant import load_config
from hotwell.simulator import Simulator


def make(reads: str, eco: bool) -> Simulator:
    cfg = load_config()
    cfg["drum"]["model"] = "astrom_bell"
    cfg["control"]["drum_level"]["three_element"] = True
    cfg["economizer"]["enabled"] = eco
    cfg["sensors"]["drum_level_reads"] = reads
    return Simulator(cfg, seed=0)


class Track:
    def __init__(self, sim: Simulator) -> None:
        a = sim.last_aux
        self.f = [a.drum_level_froth, a.drum_level_froth, 0.0, 0.0]   # min, max, t_min, t_max
        self.c = [a.drum_level_collapsed, a.drum_level_collapsed, 0.0, 0.0]
        self.hw = [a.hw_level_rel, a.hw_level_rel]
        self.mu = 0.0
        self.t0 = sim.t

    def add(self, sim: Simulator) -> None:
        a, t = sim.last_aux, sim.t - self.t0
        for r, v in ((self.f, a.drum_level_froth), (self.c, a.drum_level_collapsed)):
            if v < r[0]:
                r[0], r[2] = v, t
            if v > r[1]:
                r[1], r[3] = v, t
        self.hw = [min(self.hw[0], a.hw_level_rel), max(self.hw[1], a.hw_level_rel)]
        self.mu = max(self.mu, sim.commands.mu_x)

    def line(self, sim: Simulator) -> str:
        fo = [c for _, c in sim.engine.first_out]
        mm = lambda r: (f"{r[0] * 1e3:+7.1f} mm @{r[2]:6.1f} s .. "     # noqa: E731
                        f"{r[1] * 1e3:+7.1f} mm @{r[3]:6.1f} s")
        return (f"froth {mm(self.f)} | collapsed {mm(self.c)} | hotwell "
                f"{self.hw[0] * 1e3:+.0f}..{self.hw[1] * 1e3:+.0f} mm, max makeup {self.mu:.3f}"
                f" | end t={sim.t - self.t0:.1f} s dead={sim.disc.plant_dead} first_out {fo[:4]}")


def run(sim: Simulator, until: float, plan=(), actions_at=None) -> Track:
    tr = Track(sim)
    plan = list(plan)
    t_end = sim.t + until
    while sim.t < t_end - 0.5 * sim.dt and not sim.disc.plant_dead:
        acts = None
        if plan and sim.t >= tr.t0 + plan[0][0] - 1e-9:
            _, p, ramp = plan.pop(0)
            sim.load_driver.set_load("nonvital", p, ramp)
        if actions_at is not None and abs(sim.t - (tr.t0 + actions_at[0])) < 0.5 * sim.dt:
            acts = actions_at[1]
        sim.step(acts)
        tr.add(sim)
    return tr


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="skip the load cycle")
    a = ap.parse_args()
    for eco in (False, True):
        for reads in ("froth", "collapsed"):
            tag = f"eco={int(eco)} reads={reads:9s}"
            for mw in (36.0, 45.0, 60.0, 66.0):
                s = make(reads, eco)
                s.initialize_steady_state(mw)
                x = s.last_aux
                print(f"{tag} steady {mw:4.0f} MW: froth {x.drum_level_froth * 1e3:+8.3f} mm, "
                      f"collapsed {x.drum_level_collapsed * 1e3:+8.3f} mm, "
                      f"hotwell {x.hw_level_rel * 1e3:+.1f} mm", flush=True)
            for dmw in (6.0, -24.0):
                s = make(reads, eco)
                s.initialize_steady_state(60.0)
                nv0 = s.plant.loads.nonvital.p0
                tr = run(s, 300.0, [(10.0, nv0 + dmw * 1e6, 0.0)])
                print(f"{tag} step {dmw:+5.0f} MW: {tr.line(s)}", flush=True)
            s = make(reads, eco)
            s.initialize_steady_state(60.0)
            tr = run(s, 200.0, actions_at=(10.0, {"loop.drum_level.mode": "manual",
                                                  "fw_valve.manual_cmd": 0.0}))
            print(f"{tag} loss of feed: {tr.line(s)}", flush=True)
            if not a.quick:
                t = time.time()
                s = make(reads, eco)
                s.initialize_steady_state(66.0)
                nv0 = s.plant.loads.nonvital.p0
                tr = run(s, 5700.0, [(300.0, nv0 - 30.0e6, 300.0), (3000.0, nv0, 300.0)])
                print(f"{tag} cycle 66-36-66: {tr.line(s)} ({time.time() - t:.0f} s wall)",
                      flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
