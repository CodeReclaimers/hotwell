#!/usr/bin/env python3
"""What a fault on the panel's `frequency` instrument does to the rotor (V11).

Three wirings:
  panel     governor and speed protection both read the instrument (the plant
            before 2026-12-22)
  current   protection.yaml as shipped: UF_SHED, UF_TRIP and OVERSPEED read
            their own transmitter; the governor reads the instrument
  governor  as current, and the governor also reads the separate transmitter
            (an experiment made here by wrapping the controller; not in the plant)

Usage: PYTHONPATH=src python scripts/speed_protection.py
"""
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from hotwell import data
from hotwell.plant import load_config
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import Simulator

WIRINGS = ("panel", "current", "governor")
MODELS = ("two_state", "astrom_bell")
STUCK = ScenarioEvent(1.0, "sensor_fault", {"target": "frequency", "kind": "stuck"})
#: name -> (scenario events, action at t = 5 s, run length [s])
CASES = {
    "no fault, load lost": ((), {"loads.nonvital.connect": False}, 300.0),
    "stuck, load lost": ((STUCK,), {"loads.nonvital.connect": False}, 300.0),
    "stuck, 60 to 36 MW in 1800 s": (
        (STUCK, ScenarioEvent(5.0, "set_load",
                              {"target": "nonvital", "p0": None, "ramp_s": 1800.0})),
        {}, 2400.0),
    "drift +0.02 Hz/s": ((ScenarioEvent(1.0, "sensor_fault", {
        "target": "frequency", "kind": "drift", "rate": 0.02}),), {}, 900.0),
    "drift -0.02 Hz/s": ((ScenarioEvent(1.0, "sensor_fault", {
        "target": "frequency", "kind": "drift", "rate": -0.02}),), {}, 900.0),
    "bias -2 Hz": ((ScenarioEvent(1.0, "sensor_fault", {
        "target": "frequency", "kind": "bias", "bias": -2.0}),), {}, 300.0),
}


def panel_table(tmp: str) -> str:
    """The shipped protection table with the speed conditions on the instrument."""
    lines = data.read_text(data.protection_table_path()).splitlines()
    out, speed = [], False
    for ln in lines:
        if "- {id:" in ln:
            speed = "signal: frequency" in ln
        out.append(ln.replace("channel: protection", "channel: sensed") if speed else ln)
    p = Path(tmp) / "protection.yaml"
    p.write_text("\n".join(out) + "\n")
    return str(p)


def run(job):
    model, case, wiring = job
    events, action, t_end = CASES[case]
    cfg = load_config()
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    with tempfile.TemporaryDirectory() as tmp:
        path = panel_table(tmp) if wiring == "panel" else None
        probe = Simulator(cfg, seed=7)
        probe.initialize_steady_state(60.0)
        p0 = probe.plant.loads.nonvital.p0 - 24.0e6
        events = tuple(ScenarioEvent(e.t, e.type, {k: p0 if v is None else v
                                                   for k, v in e.params.items()})
                       for e in events)
        sim = Simulator(cfg, scenario=Scenario("speed", 7, 60.0, "islanded", events, t_end),
                        protection_path=path)
    if wiring == "governor":
        inner = sim.control.update
        sim.control.update = lambda sensed, dt: inner(
            {**sensed, "frequency": sim.sensors.last_protection.get(
                "frequency", sensed["frequency"])}, dt)
    sim.initialize_steady_state(60.0)
    lo = hi = 60.0
    above = 0.0
    shed = None
    acted = False
    while sim.t < t_end - 0.5 * sim.dt:
        act = action if action and not acted and sim.t >= 5.0 - 1e-9 else None
        acted = acted or act is not None
        obs = sim.step(act)
        f = sim._truth["frequency"]
        if not sim.disc.turbine_trip:       # the rotor coasts after a trip
            lo = min(lo, f)
        hi = max(hi, f)
        above += sim.dt * (f > 66.0)
        if shed is None and dict(obs.alarms).get("UF_SHED"):
            shed = sim.t
        if obs.plant_dead or obs.envelope_exit:
            break
    fo = sim.engine.first_out
    end = f"{fo[0][1]} at {fo[0][0]:.1f} s" if fo else "none"
    if obs.envelope_exit:
        end += f" (envelope: {obs.envelope_exit})"
    return (f"{model:11s} {case:29s} {wiring:8s} true {lo:6.2f}..{hi:6.2f} Hz, "
            f"above 66 Hz {above:6.1f} s; shed {'-' if shed is None else f'{shed:.1f} s':>7s}; "
            f"first trip {end}")


def main() -> int:
    jobs = [(m, c, w) for m in MODELS for c in CASES for w in WIRINGS]
    with ProcessPoolExecutor(max_workers=12) as ex:
        for line in ex.map(run, jobs):
            print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
