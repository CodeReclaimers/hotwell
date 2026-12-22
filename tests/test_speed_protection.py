"""Speed protection has its own transmitter (review item V11).

The under-frequency load shed, the under-frequency trip and the overspeed trip
read a protection transmitter, so a fault on the panel's `frequency` instrument
neither blinds them nor makes them act. The governor and the FREQ_LO / FREQ_HI
alarms still read the instrument."""
import pytest

from hotwell.plant import load_config
from hotwell.protection.tables import load_protection_table
from hotwell.sensors import SensorFault
from hotwell.simulator import Simulator

SPEED_TRIPS = ("UF_SHED", "UF_TRIP", "OVERSPEED")
MODELS = ("two_state", "astrom_bell")


def _sim(model, load_mw=60.0, noise=None):
    cfg = load_config()
    if noise is not None:
        cfg.setdefault("sensors", {})["noise"] = noise
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    sim = Simulator(cfg, seed=7)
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


@pytest.mark.parametrize("model", MODELS)
def test_stuck_instrument_does_not_blind_the_overspeed_trip(model):
    """Panel frequency stuck, then the non-vital load is lost. The governor sees
    60 Hz and leaves the throttle open; the rotor ran to 121 Hz with no trip."""
    sim = _sim(model)
    sim.sensors.faults["frequency"] = SensorFault(kind="stuck", t_start=0.0)
    _run(sim, 1.0)
    sim.apply_actions({"loads.nonvital.connect": False})
    lo, hi = _run(sim, 60.0)
    _show(model, sim, lo, hi)
    assert [c for _, c in sim.engine.first_out][:1] == ["OVERSPEED"]
    assert 66.0 < hi < 66.5
    assert sim.last_obs.values["frequency"] == pytest.approx(60.0, abs=0.02)


@pytest.mark.parametrize("model,first", [("two_state", "UF_TRIP"),
                                         ("astrom_bell", "DRUM_LVL_LOLO")])
def test_drifting_instrument_does_not_blind_the_underfrequency_protection(model, first):
    """The reading drifts up, so the governor slows the rotor. The shed acts on
    the true frequency, which fell to 43 Hz in 900 s with neither shed nor trip.
    In two_state the drift goes on to the under-frequency trip; in astrom_bell
    the shed from 60 MW shrinks the drum level to its low-low trip first, as it
    does with a healthy instrument (scripts/speed_protection.py)."""
    sim = _sim(model)
    sim.sensors.faults["frequency"] = SensorFault(kind="drift", rate=0.02, t_start=0.0)
    lo, hi = _run(sim, 600.0)
    _show(model, sim, lo, hi)
    assert not sim.disc.nonvital_connected
    assert [c for _, c in sim.engine.first_out][:1] == [first]
    assert (56.5 < lo < 57.0) if first == "UF_TRIP" else (58.5 < lo < 58.8)


@pytest.mark.parametrize("bias,spurious", [(-1.5, "UF_SHED"), (6.5, "OVERSPEED")])
def test_biased_instrument_does_not_fire_the_speed_protection(bias, spurious):
    """The first steps after the bias appears: the reading is past a setpoint,
    the rotor is not. (Later the governor, which does read the instrument, moves
    the true frequency.)"""
    sim = _sim("two_state")
    sim.sensors.faults["frequency"] = SensorFault(kind="bias", bias=bias, t_start=0.0)
    obs = sim.step()
    print(f"\nbias {bias}: panel {obs.values['frequency']:.2f} Hz, trip transmitter "
          f"{sim.sensors.last_protection['frequency']:.2f} Hz")
    c = load_protection_table().by_id(spurious)
    assert c.met(obs.values["frequency"])
    assert not c.met(sim.sensors.last_protection["frequency"])
    assert spurious not in dict(obs.alarms)
    assert sim.engine.first_out == [] and sim.disc.nonvital_connected
