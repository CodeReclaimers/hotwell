"""The governor and the speed protection do not use the panel's frequency
instrument (review item V11).

The governor, the under-frequency load shed, the under-frequency trip and the
overspeed trip read a separate speed transmitter. A fault on the panel's
`frequency` instrument therefore does not move the plant, blind the protection
or make it act. The FREQ_LO / FREQ_HI alarms and the operator read the
instrument."""
import pytest

from hotwell.plant import load_config
from hotwell.protection.tables import load_protection_table
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.sensors import SensorFault
from hotwell.simulator import Simulator

SPEED_TRIPS = ("UF_SHED", "UF_TRIP", "OVERSPEED")
MODELS = ("two_state", "astrom_bell")


def _sim(model, load_mw=60.0, noise=None, events=()):
    cfg = load_config()
    if noise is not None:
        cfg.setdefault("sensors", {})["noise"] = noise
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    sim = Simulator(cfg, scenario=Scenario("speed", 7, load_mw, "islanded", tuple(events),
                                           600.0))
    sim.initialize_steady_state(load_mw)
    return sim


def _run(sim, seconds):
    """Step until `seconds` have passed, a turbine trip, or the end of the run.
    Returns (min, max) of the true frequency [Hz]."""
    lo = hi = sim._truth["frequency"]
    for _ in range(int(round(seconds / sim.dt))):
        obs = sim.step()
        lo, hi = min(lo, sim._truth["frequency"]), max(hi, sim._truth["frequency"])
        if sim.disc.turbine_trip or obs.plant_dead or obs.envelope_exit:
            break
    return lo, hi


def _show(tag, sim, lo, hi):
    print(f"\n{tag}: t={sim.t:.2f} s, true frequency {lo:.2f}..{hi:.2f} Hz, "
          f"panel {sim.last_obs.values['frequency']:.2f} Hz, first_out "
          f"{sim.engine.first_out}, non-vital on {sim.disc.nonvital_connected}")


def test_channels_of_the_speed_conditions():
    t = load_protection_table()
    got = {c.id: c.channel for c in t.conditions if c.signal == "frequency"}
    print(f"\n{got}")
    assert got == {"FREQ_LO": "sensed", "FREQ_HI": "sensed",
                   **{c: "protection" for c in SPEED_TRIPS}}


def test_speed_transmitter_equals_the_instrument_without_a_fault():
    """So a run without a `frequency` fault is unchanged, noise on or off."""
    sim = _sim("two_state", noise={"frequency": {"sigma": 0.02, "tau": 0.0}})
    sim.apply_actions({"governor.load_ref_mw": 55.0})
    vals, diffs = set(), 0
    for _ in range(2000):
        obs = sim.step()
        vals.add(obs.values["frequency"])
        diffs += obs.values["frequency"] != sim.sensors.last_protection["frequency"]
    print(f"\n2000 steps, {len(vals)} distinct readings, steps that differ: {diffs}")
    assert len(vals) > 5
    assert diffs == 0


FAULTS = {"stuck": {}, "bias": {"bias": -2.0}, "drift": {"rate": 0.02},
          "lag": {"tau_s": 20.0}, "noise_increase": {"factor": 50.0}}


@pytest.mark.parametrize("model", MODELS)
def test_instrument_fault_does_not_move_the_plant(model):
    """Same load loss with and without each kind of fault on the panel
    instrument: the plant states are bit-identical, only the reading differs.
    (Before: stuck gave 121 Hz, drift 43 Hz, bias a spurious load shed.)"""
    noise = {"frequency": {"sigma": 0.005, "tau": 0.0}}
    out = {}
    for kind in ("healthy", *FAULTS):
        sim = _sim(model, noise=noise)
        if kind != "healthy":
            sim.sensors.faults["frequency"] = SensorFault(kind=kind, t_start=0.0,
                                                          **FAULTS[kind])
        _run(sim, 5.0)
        sim.apply_actions({"loads.nonvital.connect": False})
        lo, hi = _run(sim, 40.0)
        out[kind] = (sim.state_history_hash, sim.observation_hash)
        _show(f"{model} {kind}", sim, lo, hi)
    for kind in FAULTS:
        assert out[kind][0] == out["healthy"][0], kind
        assert out[kind][1] != out["healthy"][1], kind


@pytest.mark.parametrize("model", MODELS)
def test_stuck_instrument_does_not_blind_the_overspeed_trip(model):
    """Panel frequency stuck, and a throttle that moves at 0.02/s: a load step
    reaches the load shed, and the throttle cannot close fast enough after it."""
    sim = _sim(model, events=[
        ScenarioEvent(1.0, "sensor_fault", {"target": "frequency", "kind": "stuck"}),
        ScenarioEvent(1.0, "actuator_slow", {"target": "throttle", "rate_factor": 0.02}),
        ScenarioEvent(5.0, "set_load", {"target": "nonvital", "p0": 54.0e6})])
    lo, hi = _run(sim, 60.0)
    _show(model, sim, lo, hi)
    assert lo < 58.8 and not sim.disc.nonvital_connected
    assert [c for _, c in sim.engine.first_out][:1] == ["OVERSPEED"]
    assert 66.0 < hi < 66.5
    assert sim.last_obs.values["frequency"] == pytest.approx(60.0, abs=0.02)


@pytest.mark.parametrize("model", MODELS)
def test_stuck_instrument_does_not_blind_the_underfrequency_trip(model):
    """Panel frequency stuck, and a vital load the turbine cannot carry: the
    load shed is not enough and the under-frequency trip follows."""
    sim = _sim(model, events=[
        ScenarioEvent(1.0, "sensor_fault", {"target": "frequency", "kind": "stuck"}),
        ScenarioEvent(5.0, "set_load", {"target": "vital", "p0": 90.0e6})])
    lo, hi = _run(sim, 60.0)
    _show(model, sim, lo, hi)
    assert not sim.disc.nonvital_connected
    assert [c for _, c in sim.engine.first_out][:1] == ["UF_TRIP"]
    assert lo < 57.0
    assert sim.last_obs.values["frequency"] == pytest.approx(60.0, abs=0.02)


def test_operator_trimming_to_a_wrong_reading_still_moves_the_plant():
    """The remaining path from the instrument to the plant: a -0.5 Hz bias, and
    an operator who raises the load reference until the panel reads 60 Hz."""
    sim = _sim("two_state")
    sim.sensors.faults["frequency"] = SensorFault(kind="bias", bias=-0.5, t_start=0.0)
    _run(sim, 10.0)
    before = sim._truth["frequency"]
    ref = 60.0
    for _ in range(12):
        err = 60.0 - sim.last_obs.values["frequency"]
        ref += max(-2.0, min(2.0, 20.0 * err))
        sim.apply_actions({"governor.load_ref_mw": ref})
        _run(sim, 30.0)
    print(f"\ntrue frequency {before:.2f} -> {sim._truth['frequency']:.2f} Hz, panel "
          f"{sim.last_obs.values['frequency']:.2f} Hz, load reference {ref:.1f} MW")
    assert before == pytest.approx(60.0, abs=0.02)
    assert sim._truth["frequency"] == pytest.approx(60.5, abs=0.05)


@pytest.mark.parametrize("bias,spurious", [(-1.5, "UF_SHED"), (6.5, "OVERSPEED")])
def test_biased_instrument_does_not_fire_the_speed_protection(bias, spurious):
    """The panel reading is past a setpoint, the rotor is not."""
    sim = _sim("two_state")
    sim.sensors.faults["frequency"] = SensorFault(kind="bias", bias=bias, t_start=0.0)
    _run(sim, 20.0)
    obs = sim.last_obs
    print(f"\nbias {bias}: panel {obs.values['frequency']:.2f} Hz, trip transmitter "
          f"{sim.sensors.last_protection['frequency']:.2f} Hz")
    c = load_protection_table().by_id(spurious)
    assert c.met(obs.values["frequency"])
    assert not c.met(sim.sensors.last_protection["frequency"])
    assert spurious not in dict(obs.alarms)
    assert sim.engine.first_out == [] and sim.disc.nonvital_connected
