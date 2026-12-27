"""Add scenario events to a running simulator: Simulator.insert_events (0.6)."""
import copy
import math

import pytest

from hotwell.plant import load_config
from hotwell.recorder import ActionRecorder
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import Simulator


def ev(t, etype="trip_pump", **p):
    return ScenarioEvent(t, etype, p or {"target": "cp1"})


def make(events=(), **kw):
    sim = Simulator(load_config(), scenario=Scenario("ins", 1, 60.0, "islanded",
                                                     tuple(events), 1e6, **kw))
    sim.initialize_steady_state(60.0)
    return sim


def steps(sim, n):
    for _ in range(n):
        sim.step()
    return sim


def hashes(sim):
    return sim.state_history_hash, sim.observation_hash


OLD = (ev(1.0, "set_air_ingress", value=0.2), ev(8.0, "set_air_ingress", value=0.1))
NEW = (ev(6.0, "set_load", target="vital", p0=1.0e7),
       ev(9.0, "sensor_fault", target="drum_level", kind="bias", bias=0.05))


def test_same_run_as_if_the_events_had_always_been_there():
    a = steps(make(sorted((*OLD, *NEW), key=lambda e: e.t)), 300)
    b = steps(make(OLD), 100)
    b.insert_events(NEW[::-1])                 # order given does not matter across times
    steps(b, 200)
    plain = steps(make(OLD), 300)
    print(f"\nfrom the start {hashes(a)[0][:12]}, inserted {hashes(b)[0][:12]}, "
          f"without {hashes(plain)[0][:12]}")
    assert hashes(a) == hashes(b) != hashes(plain)


def test_equal_times_keep_existing_first_then_the_order_given():
    sim = steps(make((ev(8.0, "set_air_ingress", value=0.1),)), 20)
    sim.insert_events([ev(8.0, "set_air_ingress", value=v) for v in (0.3, 0.2)])
    assert [e.params["value"] for e in sim.scenario.events] == [0.1, 0.3, 0.2]
    while sim.t < 8.5:
        sim.step()
    assert sim.disc.air_ingress == 0.2


def test_an_event_fires_on_the_step_a_scenario_event_would():
    a, b = make((ev(2.0),)), steps(make(), 39)
    b.insert_events([ev(2.0)])
    for s in (a, b):
        while s.disc.pump_modes["cp1"] == "running":
            s.step()
    print(f"\nboth trip at {a.t:.2f} s")
    assert a.t == b.t


@pytest.mark.parametrize("t", [0.0, 0.95, 1.0, math.nan, math.inf])
def test_the_present_and_the_past_are_refused(t):
    sim = steps(make(OLD), 20)
    before = sim.scenario
    assert sim.t == 1.0
    with pytest.raises(ValueError, match="time"):
        sim.insert_events([ev(5.0), ev(t)])
    assert sim.scenario is before, "one bad event refuses the whole call"


@pytest.mark.parametrize("event, words", [
    (ev(5.0, "no_such_event"), "unknown event type"),
    (ev(5.0, "sensor_fault", target="nothing", kind="stuck"), "unknown target instrument"),
    (ev(5.0, "sensor_fault", target="drum_level", kind="lag"), "missing"),
    (ev(5.0, "set_load", target="vital", p0=-1.0), "p0 >= 0"),
    (ev(5.0, "firing_degrade", eta_factor=0.0), "eta_factor"),
    (ev(5.0, "sensor_fault", target="heating_flow", kind="stuck"), "no instrument"),
    (ev(5.0, "trip_battery", reason="x"), "no battery"),
    (ev(5.0, "actuator_stuck", target="reboiler_valve"), "no reboiler"),
])
def test_refused_as_when_a_scenario_is_loaded(event, words):
    sim = make()
    before = sim.scenario
    with pytest.raises(ValueError, match=words):
        sim.insert_events([ev(4.0), event])
    assert sim.scenario is before


def test_daily_load_still_excludes_a_nonvital_load_step():
    sim = make(daily_load=((0.0, 60.0), (24.0, 60.0)))
    with pytest.raises(ValueError, match="daily_load"):
        sim.insert_events([ev(5.0, "set_load", target="nonvital", p0=1e7)])
    sim.insert_events([ev(5.0, "set_load", target="vital", p0=1e7)])


def test_a_run_without_a_scenario_is_refused():
    sim = Simulator(load_config(), seed=1)
    sim.initialize_steady_state(60.0)
    with pytest.raises(ValueError, match="scenario"):
        sim.insert_events([ev(5.0)])


def test_the_original_scenario_and_other_copies_are_untouched():
    sim = steps(make(OLD), 40)
    sc = sim.scenario
    params = {"target": "vital", "p0": 1.0e7}
    twin = copy.deepcopy(sim, {id(sc): sc, **{id(h): h.copy()
                                              for h in (sim._hash, sim._obs_hash)}})
    twin.insert_events([ScenarioEvent(4.0, "set_load", params)])
    params["p0"] = 0.0
    assert sim.scenario is sc and sc.events == OLD
    assert twin.scenario.events[1].params["p0"] == 1.0e7


def test_a_recording_replays_inserted_events():
    sim = make(OLD)
    rec = ActionRecorder(sim)
    for k in range(300):
        if k == 100:
            sim.insert_events(NEW)
        rec.step({"governor.load_ref_mw": 58.0} if k == 150 else None)
    again = Simulator(load_config(), scenario=rec.to_scenario())
    again.initialize_steady_state(60.0)
    assert hashes(steps(again, 300)) == hashes(sim)
