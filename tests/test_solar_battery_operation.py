"""Alarms, faults, planning procedure and manual names for the optional solar
field and battery (stage 1, step 4)."""
import numpy as np
import pytest

from hotwell.plant import load_config
from hotwell.procedures import ProcedureRunner, load_procedures
from hotwell.protection.tables import load_protection_table
from hotwell.scenario import Scenario, ScenarioEvent, load_scenario
from hotwell.sensors import OPTIONAL_INSTRUMENTS
from hotwell.simulator import Simulator
from hotwell.units import INSTRUMENT_UNITS, OPTIONAL_INSTRUMENT_UNITS, fmt

DT = 0.05
BOTH = ("solar", "battery")


def _sim(events=(), hour=0.0, load=60.0, charge=0.5, on=True):
    cfg = load_config()
    cfg["solar"]["enabled"] = cfg["battery"]["enabled"] = on
    cfg["battery"]["charge_init"] = charge
    sim = Simulator(cfg, scenario=Scenario("op", 3, load, "islanded", tuple(events), 1e6,
                                           start_hour=hour))
    sim.initialize_steady_state(load)
    return sim


def _trace(sim, seconds, *names):
    out = []
    for _ in range(round(seconds / DT)):
        v = sim.step().values
        out.append([v[n] for n in names])
    return np.array(out)


def _alarms(sim):
    return {a for a, _ in sim.last_obs.alarms}


# -------------------------------------------------------------- alarms

def test_optional_windows_exist_only_with_the_equipment():
    base = {c.id for c in load_protection_table().conditions}
    full = {c.id for c in load_protection_table(options=BOTH).conditions}
    assert full - base == {"GEN_LO", "BATT_LO", "BATT_HI"}
    assert {c.id for c in _sim(on=False).engine.table.conditions} == base
    assert {c.id for c in _sim().engine.table.conditions} == full
    assert {c.id for c in load_protection_table(options=("solar",)).conditions} - base \
        == {"GEN_LO"}


@pytest.mark.parametrize("charge, window", [(0.14, "BATT_LO"), (0.86, "BATT_HI")])
def test_charge_alarms(charge, window):
    sim = _sim(charge=charge)
    _trace(sim, 15, "mw_out")
    assert _alarms(sim) == {window}


def test_low_generator_alarm():
    sim = _sim(load=56.0, hour=12.0)       # 24 MW of sun leaves 32 MW
    _trace(sim, 35, "mw_out")
    assert _alarms(sim) == {"GEN_LO"}
    sim = _sim(load=60.0, hour=12.0)       # 36 MW: the lowest tested load, no alarm
    _trace(sim, 60, "mw_out")
    assert not _alarms(sim)


# -------------------------------------------------------------- faults

def test_part_of_the_field_lost_lowers_power_but_not_sunlight():
    ev = ScenarioEvent(5.0, "solar_degrade", {"output_factor": 0.75})
    sim = _sim([ev], hour=12.0)
    tr = _trace(sim, 60, "sunlight", "solar_power")
    print(f"sunlight {tr[0, 0]:.0f} -> {tr[-1, 0]:.0f}, power {tr[0, 1] / 1e6:.1f} -> "
          f"{tr[-1, 1] / 1e6:.1f} MW")
    assert abs(tr[-1, 0] - tr[0, 0]) <= 1.0
    assert tr[-1, 1] == pytest.approx(0.75 * tr[0, 1], abs=1.5e5)


def test_reduced_battery_power():
    ev = ScenarioEvent(0.0, "battery_power_loss", {"power_factor": 0.4})
    sim = _sim([ev])
    sim.step({"loop.battery.mode": "manual"})
    sim.step({"battery.power_mw": 20.0})
    p = _trace(sim, 260, "battery_power")[:, 0]
    assert p.max() == pytest.approx(8e6, abs=1e5)


def test_reduced_capacity_keeps_the_reading_and_moves_it_faster():
    rate = {}
    for f in (1.0, 0.5):
        sim = _sim([ScenarioEvent(1.0, "battery_capacity_loss", {"capacity_factor": f})])
        sim.step({"loop.battery.mode": "manual"})
        _trace(sim, 2, "battery_charge")
        assert sim.battery.charge == pytest.approx(0.5, abs=1e-6)
        sim.step({"battery.power_mw": 4.0})
        _trace(sim, 60, "battery_charge")
        c0 = sim.battery.charge
        _trace(sim, 600, "battery_charge")
        rate[f] = c0 - sim.battery.charge
    print(rate)
    assert rate[0.5] == pytest.approx(2.0 * rate[1.0], rel=1e-3)


def test_battery_trip_event():
    sim = _sim([ScenarioEvent(200.0, "trip_battery", {"reason": "overtemperature"})], load=56.0)
    sim.step({"battery.gen_target_mw": 50.0, "governor.load_ref_mw": 50.0})
    _trace(sim, 199, "mw_out")
    assert sim.battery.power == pytest.approx(6e6, abs=3e5)
    _trace(sim, 2, "mw_out")
    assert sim.last_obs.values["battery_power"] == 0.0
    assert sim.last_obs.indications["battery_connected"] is False
    assert sim.engine.first_out[-1][1] == "BATTERY_TRIP:overtemperature"


@pytest.mark.parametrize("etype, params", [
    ("solar_degrade", {"output_factor": 0.5}), ("battery_power_loss", {"power_factor": 0.5}),
    ("battery_capacity_loss", {"capacity_factor": 0.5}), ("trip_battery", {})])
def test_equipment_faults_are_refused_without_the_equipment(etype, params):
    with pytest.raises(ValueError, match=etype):
        _sim([ScenarioEvent(1.0, etype, params)], on=False)


def test_equipment_faults_load_from_a_scenario_file(tmp_path):
    f = tmp_path / "s.yaml"
    f.write_text("name: s\ninit: {load_mw: 60}\nend: {max_t: 1}\nevents:\n"
                 "  - {t: 0, type: trip_battery, reason: test}\n"
                 "  - {t: 0, type: solar_degrade, output_factor: 0.5, ramp_s: 10}\n")
    assert len(load_scenario(f).events) == 2
    f.write_text(f.read_text().replace("0.5", "-1"))
    with pytest.raises(ValueError, match="output_factor"):
        load_scenario(f)


# ----------------------------------------------------------- procedure

def test_optional_procedures_are_separate():
    assert set(load_procedures(options=("battery",))) - set(load_procedures()) == {"NOP-05"}


@pytest.mark.parametrize("target", [50.0, 60.0])
def test_planning_procedure_moves_the_generator_and_restores_frequency(target):
    sim = _sim(load=56.0)
    r = ProcedureRunner(load_procedures(options=("battery",)))
    r.start("NOP-05", {"target_mw": target}, sim.t)
    f = []
    while sim.t < 900.0 and (r.busy or sim.t < 1.0):
        f.append(sim.step(r.tick(sim.last_obs, sim.loop_state(), sim.t) or None)
                 .values["frequency"])
    print("\n".join(r.shift_log()), f"\nf {min(f):.2f} to {max(f):.2f} Hz")
    assert r.log[-1].outcome == "completed" and not sim.rejected
    assert sim.last_obs.values["mw_out"] == pytest.approx(target * 1e6, abs=3e5)
    assert abs(f[-1] - 60.0) <= 0.05 and 59.5 < min(f) and max(f) < 60.5


def test_planning_procedure_waits_for_the_battery_to_move():
    """With instrument noise off, frequency is still 60 Hz just after the target is
    set; the procedure must not take that as finished."""
    sim = _sim(load=46.0)
    r = ProcedureRunner(load_procedures(options=("battery",)))
    r.start("NOP-05", {"target_mw": 48.0}, sim.t)
    while sim.t < 900.0 and (r.busy or sim.t < 1.0):
        sim.step(r.tick(sim.last_obs, sim.loop_state(), sim.t) or None)
    f, ref = sim.last_obs.values["frequency"], sim.loop_state()["load_ref_mw"]
    print("\n".join(r.shift_log()), f"\nf {f:.2f} Hz, load reference {ref:.1f} MW")
    assert abs(f - 60.0) <= 0.03 and ref == pytest.approx(48.0, abs=0.7)


def test_planning_procedure_warns_near_a_charge_limit():
    sim = _sim(load=56.0, charge=0.125)
    r = ProcedureRunner(load_procedures(options=("battery",)))
    r.start("NOP-05", {"target_mw": 50.0}, sim.t)
    while sim.t < 900.0 and (r.busy or sim.t < 1.0):
        sim.step(r.tick(sim.last_obs, sim.loop_state(), sim.t) or None)
    assert r.log[-1].outcome == "replan"


# --------------------------------------------------------------- units

def test_optional_units_are_complete_and_separate():
    names = {s.name for specs in OPTIONAL_INSTRUMENTS.values() for s in specs}
    assert set(OPTIONAL_INSTRUMENT_UNITS) == names
    assert not names & set(INSTRUMENT_UNITS)
    assert fmt("battery_power", -5e6) == "-5.0 MW" and fmt("battery_charge", 0.5) == "50 %"
