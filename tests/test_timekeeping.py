"""Simulation time must be exact in steps.

Through 0.4.1 time was accumulated as t += 0.05. The sum drifts (about -4e-6 s
after 48 h), and comparisons against it were off by one step part of the time:
a protection delay of N steps took N or N+1 steps depending on when the
condition began, and a scenario event at a whole second fired one step late
from about t = 1702 s on.

Every test prints what it measured.
"""
from collections import Counter

from hotwell.plant import load_config
from hotwell.protection.interlocks import ProtectionEngine
from hotwell.protection.tables import load_protection_table
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import DT, Simulator


def _sim(events, max_t):
    sc = Scenario(name="t", seed=0, load_mw=60.0, mode="auto", events=tuple(events), max_t=max_t)
    sim = Simulator(load_config(), scenario=sc)
    sim.initialize_steady_state(60.0)
    return sim


def test_time_is_the_step_count_times_dt():
    sim = _sim([], 2000.0)
    worst = 0.0
    for n in range(1, 40001):
        sim.step()
        worst = max(worst, abs(sim.t - n * DT))
    print(f"40000 steps: sim.t = {sim.t!r}; worst |t - n*dt| = {worst:.3e} s")
    assert sim.t == 40000 * DT
    assert worst == 0.0


def test_protection_delay_is_the_same_number_of_steps_whenever_it_starts():
    """HOTWELL_HI has a 5 s delay = 100 steps. Feed the engine the times the
    simulator produces and start the condition at many different steps."""
    table = load_protection_table()
    cond = table.by_id("HOTWELL_HI")
    want = round(cond.delay / DT)
    sim_times = [n * DT for n in range(0, 200200)]
    counts = Counter()
    for start in range(1, 200000, 37):
        eng = ProtectionEngine(table)
        sensed = {c.signal: 0.0 for c in table.conditions}
        # every other condition far from its setpoint is not needed: only this id is read back
        k = 0
        while True:
            vals = dict(sensed)
            vals["hotwell_level"] = 0.9
            eng.evaluate(sim_times[start + k], vals, {"protection": vals, "process": vals})
            if ("HOTWELL_HI", "active") in eng.alarm_states():
                break
            k += 1
            assert k < want + 5
        counts[k - want] += 1
    print(f"delay {cond.delay} s = {want} steps; extra steps by start time: {dict(counts)}")
    assert set(counts) == {0}


def test_scenario_event_late_in_a_run_fires_on_its_own_step():
    """A CP-1 trip scheduled at 1800.0 s must be recorded at exactly 1800.0 s
    (step 36000), as one at 100.0 s is recorded at step 2000."""
    out = {}
    for t_ev in (100.0, 1800.0):
        sim = _sim([ScenarioEvent(t_ev, "trip_pump", {"target": "cp1", "reason": "overload"})],
                   t_ev + 1.0)
        sim.run(t_ev + 1.0)
        t_rec = [t for t, c in sim.engine.first_out if c.startswith("CP1_TRIP")][0]
        out[t_ev] = t_rec
        print(f"event at {t_ev} s recorded at {t_rec!r} s (step offset {round((t_rec - t_ev) / DT)})")
    assert out[100.0] == 100.0
    assert out[1800.0] == 1800.0
