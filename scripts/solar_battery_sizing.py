#!/usr/bin/env python3
"""Sizing study for the proposed solar + battery option (design note
docs/design/solar-battery-stage1.md). No solar or battery component exists yet.

    python scripts/solar_battery_sizing.py balance   # seconds
    python scripts/solar_battery_sizing.py clouds    # about a minute, parallel

balance: static power balance over one day, one-minute steps. The battery
  makes one charge/discharge cycle: it fills the lowest part of the net load
  and shaves the highest part, within its power and energy limits. Losses are
  included. It gives the best case (load and sun known in advance).
clouds: the plant as it is now. Losing solar power is the same to the generator
  as gaining load, so a cloud is a ramp of the non-vital block. No battery, and
  the operator does nothing.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from math import cos, pi, radians, sin

import numpy as np

#: proposed daily load, gross MW including station service (hour, MW), linear
LOAD_H = [(0, 46), (4, 40), (6, 42), (9, 56), (16, 56), (18.5, 66), (21, 66), (24, 46)]
LATITUDE_DEG, DECLINATION_DEG = 35.0, 0.0   # equinox: 12 h of daylight
ETA_ONE_WAY = 0.95                          # battery + inverter, each direction
MINUTES = np.arange(1440) / 60.0


def clear_sky(hour: np.ndarray) -> np.ndarray:
    """Fraction of rated solar output: sin(elevation)^1.15 / its noon value."""
    la, de = radians(LATITUDE_DEG), radians(DECLINATION_DEG)
    s = sin(la) * sin(de) + cos(la) * cos(de) * np.cos((hour - 12.0) * pi / 12.0)
    noon = sin(la) * sin(de) + cos(la) * cos(de)
    return np.clip(s / noon, 0.0, None) ** 1.15


def _bisect(f, lo, hi):
    """Root of increasing f on [lo, hi]."""
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if f(mid) < 0.0 else (lo, mid)
    return 0.5 * (lo + hi)


def shift(net: np.ndarray, p_max: float, e_use: float):
    """Generator MW after one battery cycle of e_use MWh stored."""
    def charge(lvl):
        return np.clip(lvl - net, 0.0, p_max)

    def disch(lvl):
        return np.clip(net - lvl, 0.0, p_max)

    def stored(lvl):
        return charge(lvl).sum() / 60.0 * ETA_ONE_WAY

    def drawn(lvl):
        return disch(lvl).sum() / 60.0 / ETA_ONE_WAY

    a, b = net.min(), net.max()
    # flat limit: both levels meet when the battery is larger than needed
    meet = _bisect(lambda v: stored(v) - drawn(v), a, b)
    e = min(e_use, stored(meet))
    lo = _bisect(lambda v: stored(v) - e, a, b)
    hi = _bisect(lambda v: e - drawn(v), a, b)
    return net + charge(lo) - disch(hi), e


def balance() -> None:
    load = np.interp(MINUTES, *zip(*LOAD_H, strict=True))
    sun = clear_sky(MINUTES)
    print(f"load: {load.min():.0f} to {load.max():.0f} MW, {load.sum() / 60:.0f} MWh/day; "
          f"clear-sky day = {sun.sum() / 60:.2f} h at rated solar output")
    print("usable = 80 % of the nameplate energy (10 % to 90 % charge)\n")
    print(f"{'solar':>6} {'sky':>5} {'battery':>14} {'net load MW':>13} "
          f"{'generator MW':>13} {'swing':>6} {'stored':>7}")
    for ps in (16.0, 24.0, 32.0):
        for sky, k in (("clear", 1.0), ("dull", 0.25)):
            net = load - ps * k * sun
            for p, e in ((0, 0), (12, 48), (20, 80), (20, 120)):
                g, used = shift(net, p, 0.8 * e) if e else (net, 0.0)
                print(f"{ps:6.0f} {sky:>5} {p:4.0f} MW {e:4.0f} MWh "
                      f"{net.min():6.1f}-{net.max():5.1f}  {g.min():6.1f}-{g.max():5.1f} "
                      f"{g.max() - g.min():6.1f} {used:7.1f}")
        print()


def _cloud(case):
    from hotwell.plant import load_config
    from hotwell.scenario import Scenario, ScenarioEvent
    from hotwell.simulator import Simulator
    model, dp, ramp = case
    cfg = load_config(None)
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    start = 36.0 if dp > 0 else 60.0
    probe = Simulator(cfg)
    probe.initialize_steady_state(start)
    p0 = probe.plant.loads.nonvital.p0
    ev = ScenarioEvent(60.0, "set_load",
                       {"target": "nonvital", "p0": p0 + dp * 1e6, "ramp_s": ramp})
    sim = Simulator(cfg, scenario=Scenario("cloud", 0, start, "islanded", (ev,), 900.0))
    sim.initialize_steady_state(start)
    f, lvl, p = [], [], []
    alarms: set[str] = set()
    while sim.t < 900.0:
        o = sim.step()
        f.append(o.values["frequency"])
        lvl.append(o.values["drum_level"])
        p.append(o.values["drum_pressure"] / 1e6)
        alarms |= {a for a, _ in o.alarms}
        if o.envelope_exit or o.plant_dead:
            break
    return (model, start, dp, ramp, min(f), max(f), f[-1], min(lvl), max(lvl), min(p), max(p),
            " ".join(sorted(alarms)) or "-")


def clouds(jobs: int) -> None:
    cases = [(m, dp, r) for m in ("two_state", "astrom_bell")
             for dp in (12.0, 18.0, 24.0, -18.0) for r in (30.0, 60.0, 180.0)]
    print("solar lost (+) or regained (-) as a load ramp; starts at 36 MW (+) or 60 MW (-)")
    print(f"{'model':<12} {'start':>5} {'change':>6} {'ramp s':>6} {'f min':>6} {'f max':>6} "
          f"{'f end':>6} {'level m':>13} {'pressure MPa':>12}  alarms")
    with ProcessPoolExecutor(jobs) as ex:
        for r in ex.map(_cloud, cases):
            print(f"{r[0]:<12} {r[1]:5.0f} {r[2]:+6.0f} {r[3]:6.0f} {r[4]:6.2f} {r[5]:6.2f} "
                  f"{r[6]:6.2f} {r[7]:+6.3f}/{r[8]:+.3f} {r[9]:6.2f}-{r[10]:.2f}  {r[11]}",
                  flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("part", choices=("balance", "clouds"))
    ap.add_argument("-j", type=int, default=8)
    a = ap.parse_args()
    balance() if a.part == "balance" else clouds(a.j)
