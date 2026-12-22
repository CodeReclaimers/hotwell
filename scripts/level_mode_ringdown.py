#!/usr/bin/env python3
"""Ring-down of the slow drum-level mode under three-element feedwater control.

Diagnostic for the instability the M4 quiet-day run exposed (HANDOFF, 0.4.0
"known issue: AB + 3E slow level mode"). Noise-free: the non-vital block's
demand set to 54 MW at t = 300 s (+6.83 MW from its 47.17 MW init) and held;
TRUE drum level recorded at 1 Hz; extrema of its 60 s moving average, relative
to the last hour's mean.

Usage:
    python scripts/level_mode_ringdown.py [--drum two_state|astrom_bell]
        [--trim-kp KP] [--trim-ki KI] [--hours H]

Damping estimate: log decrement between same-sign extrema,
delta = ln|x_i / x_{i+2}|, zeta = delta / sqrt(4 pi^2 + delta^2). Only
extrema above 10 % of the largest deviation count, so the estimate isn't
fitted to the noise floor of a decayed response. A well-damped response
leaves fewer than three such extrema, so a half-cycle estimate from the
first downward extremum and the one after it
(|x1/x2| = exp(pi zeta / sqrt(1 - zeta^2))) and an envelope ratio (largest
|deviation| in the last 2 h over the first peak) are also reported.
"""
from __future__ import annotations

import argparse

import numpy as np

from hotwell.plant import load_config
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import Simulator


def ringdown(drum: str = "astrom_bell", trim: dict | None = None,
             hours: float = 6.0) -> dict:
    cfg = load_config()
    cfg["drum"]["model"] = drum
    cfg["control"]["drum_level"]["three_element"] = True
    for k, v in (trim or {}).items():
        cfg["control"]["drum_level_3e"]["trim"][k] = v
    t_end = hours * 3600.0
    sc = Scenario("level_mode_ringdown", 42, 60.0, "islanded",
                  (ScenarioEvent(300.0, "set_load", {"target": "nonvital", "p0": 54.0e6}),),
                  t_end)
    sim = Simulator(cfg, scenario=sc)
    sim.initialize_steady_state(60.0)
    tt, lv, trim_out = [], [], []
    k = 0
    while sim.t < t_end - 0.5 * sim.dt:
        sim.step()
        k += 1
        if k % 20 == 0:
            tt.append(sim.t)
            lv.append(sim.last_aux.drum_level_froth)
            trim_out.append(sim.control.fw_trim.output)
    tt, lv, trim_out = map(np.array, (tt, lv, trim_out))
    post = tt > 400.0
    x = lv[post] - np.mean(lv[tt > t_end - 3600.0])
    t = tt[post]
    xs = np.convolve(x, np.ones(61) / 61, mode="same")
    d = np.diff(xs)
    idx = np.where(np.sign(d[1:]) != np.sign(d[:-1]))[0] + 1
    floor = 0.1 * float(np.max(np.abs(xs)))
    ext = [(float(t[i]), float(xs[i])) for i in idx if abs(xs[i]) > floor]
    # keep alternating-sign extrema only (first of each run)
    alt: list[tuple[float, float]] = []
    for e in ext:
        if not alt or np.sign(e[1]) != np.sign(alt[-1][1]):
            alt.append(e)
    pairs = [(alt[i], alt[i + 2]) for i in range(len(alt) - 2)]
    periods = [b[0] - a[0] for a, b in pairs]
    decs = [float(np.log(abs(a[1] / b[1]))) for a, b in pairs]
    zetas = [dl / float(np.sqrt(4 * np.pi ** 2 + dl ** 2)) for dl in decs]
    # Half-cycle estimate for well-damped responses that leave < 3 extrema above
    # the floor: |x1/x2| over half a period = exp(pi*zeta/sqrt(1-zeta^2)).
    # The half cycle starts at the first DOWNWARD extremum. The disturbance is
    # a load increase: on the Astrom-Bell drum the level first swells (a fast
    # steam-volume response), then the slow mode begins with a downward swing,
    # and swell-to-undershoot is not a ring-down ratio. Starting at the largest
    # extremum (until 2026-12-22) picked the swell once the transmitters read
    # the collapsed level: +29.7 mm against -21.8 mm.
    zeta_half = None
    half_cycle = None
    i0 = next((i for i, (_, x) in enumerate(alt) if x < 0.0), None)
    if i0 is not None and i0 + 1 < len(alt):
        half_cycle = (alt[i0], alt[i0 + 1])
        dh = float(np.log(abs(alt[i0][1] / alt[i0 + 1][1])))
        zeta_half = dh / float(np.sqrt(np.pi ** 2 + dh ** 2))
    # Envelope check that works damped or not: residual oscillation in the
    # window [t_end - 2 h, t_end] relative to the first peak.
    late = t > t_end - 7200.0
    first_peak = abs(alt[0][1]) if alt else float(np.max(np.abs(xs)))
    late_ratio = float(np.max(np.abs(xs[late]))) / first_peak if first_peak else 0.0
    rel0 = lv - lv[0]  # level relative to the initial steady state (D18's measure)
    i1800 = int(np.argmin(np.abs(tt - 1800.0)))
    return {"drum": drum, "trim": trim or {}, "extrema": alt, "periods": periods,
            "peak_abs_mm": float(rel0[np.argmax(np.abs(rel0))] * 1e3),
            "t_peak_abs": float(tt[np.argmax(np.abs(rel0))]),
            "level_1800_mm": float(rel0[i1800] * 1e3),
            "log_decrements": decs, "zetas": zetas, "zeta_half_cycle": zeta_half,
            "half_cycle": half_cycle,
            "late_over_first_peak": late_ratio,
            "std_after_1h_mm": float(np.std(lv[tt > 3600.0]) * 1e3),
            "max_dev_mm": float(np.max(np.abs(x)) * 1e3),
            "trim_range": (float(trim_out.min()), float(trim_out.max()))}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--drum", choices=("two_state", "astrom_bell"), default="astrom_bell")
    ap.add_argument("--trim-kp", type=float, default=None)
    ap.add_argument("--trim-ki", type=float, default=None)
    ap.add_argument("--hours", type=float, default=6.0)
    a = ap.parse_args()
    trim = {k: v for k, v in (("kp", a.trim_kp), ("ki", a.trim_ki)) if v is not None}
    r = ringdown(a.drum, trim, a.hours)
    print(f"drum {r['drum']}, 3E trim overrides {r['trim'] or 'none'}, {a.hours} h")
    print(f"level std after 1 h {r['std_after_1h_mm']:.1f} mm; max |dev| {r['max_dev_mm']:.1f} mm; "
          f"trim output {r['trim_range'][0]:.2f}..{r['trim_range'][1]:.2f} kg/s (limits +-25)")
    print(f"load-step response vs initial level: peak {r['peak_abs_mm']:+.1f} mm at "
          f"t = {r['t_peak_abs']:.0f} s; at t = 1800 s {r['level_1800_mm']:+.1f} mm")
    print("alternating extrema (t s, mm): "
          + ", ".join(f"({t:.0f}, {x * 1e3:+.1f})" for t, x in r["extrema"][:12]))
    print("periods (s): " + ", ".join(f"{p:.0f}" for p in r["periods"][:8]))
    print("log decrements: " + ", ".join(f"{v:+.3f}" for v in r["log_decrements"][:8]))
    print("zeta: " + ", ".join(f"{v:+.3f}" for v in r["zetas"][:8]))
    zh = r["zeta_half_cycle"]
    hc = r["half_cycle"]
    print("zeta (half cycle from the first downward extremum): "
          + (f"{zh:+.3f} from ({hc[0][0]:.0f} s, {hc[0][1] * 1e3:+.1f} mm) -> "
             f"({hc[1][0]:.0f} s, {hc[1][1] * 1e3:+.1f} mm)" if zh is not None else "n/a"))
    print(f"late (last 2 h) max |dev| / first peak: {r['late_over_first_peak']:.3f}")


if __name__ == "__main__":
    main()
