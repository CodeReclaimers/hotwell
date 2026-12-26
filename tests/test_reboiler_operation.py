"""Operating the optional reboiler: actions, trips, alarms, faults, procedure."""
import pytest

from hotwell.actions import OPTIONAL_ACTIONS
from hotwell.plant import load_config
from hotwell.procedures import ProcedureRunner, load_procedures
from hotwell.protection.tables import load_protection_table
from hotwell.recorder import ActionRecorder, drive
from hotwell.scenario import Scenario, ScenarioEvent, load_scenario
from hotwell.simulator import Simulator

WINDOWS = {"RB_LVL_HI", "RB_LVL_HIHI", "RB_LVL_LO", "HEAT_P_HI", "HEAT_P_HIHI", "HEAT_P_LO"}
RB = ("reboiler",)


def make(events=(), mw=60.0, t_out=258.15, model="two_state", on=True):
    cfg = load_config()
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    cfg["reboiler"].update(enabled=on, t_outdoor=t_out)
    evs = tuple(ScenarioEvent(t, k, p) for t, k, p in events)
    sim = Simulator(cfg, scenario=Scenario("rb", 3, mw, "islanded", evs, 1e6))
    sim.initialize_steady_state(mw)
    return sim


def run(sim, seconds, until=None):
    for _ in range(round(seconds / sim.dt)):
        sim.step()
        assert sim.envelope_exit is None, sim.envelope_exit
        if until is not None and until(sim):
            return True
    return until is None


def alarms(sim):
    return {a for a, _ in sim.last_obs.alarms}


def test_windows_and_actions_come_only_with_the_equipment():
    base = {c.id for c in load_protection_table().conditions}
    assert {c.id for c in load_protection_table(options=RB).conditions} - base == WINDOWS
    sim = make(on=False)
    for spec in OPTIONAL_ACTIONS["reboiler"]:
        v = {"bool": True, "float": 1.0, "str": "auto"}[spec.kind]
        sim.step({spec.key: v})
    print([r.reason for r in sim.rejected])
    assert len(sim.rejected) == len(OPTIONAL_ACTIONS["reboiler"])
    assert not any(k.startswith(("reboiler", "heat")) for k in sim.last_obs.indications)


def test_normal_running_has_no_alarm():
    sim = make()
    run(sim, 120)
    assert alarms(sim) == set()
    assert sim.last_obs.indications["reboiler_open"] is True
    assert sim.last_obs.indications["heat_limited"] is False


def test_close_and_open():
    sim = make()
    sim.step({"reboiler.open": False})
    run(sim, 1)
    assert sim.last_aux.reboiler.m_steam == 0.0
    assert sim.last_obs.indications["reboiler_open"] is False
    run(sim, 300)
    print("shut for 300 s:", sorted(alarms(sim)), sim.last_obs.values["heating_pressure"])
    assert alarms(sim) == {"HEAT_P_LO"}
    sim.step({"reboiler.open": True})
    lo = []
    run(sim, 600, lambda s: lo.append(s.last_obs.values["drum_pressure"]))
    print(f"reopened without preparation: lowest drum pressure {min(lo) / 1e6:.2f} MPa, heat "
          f"{sim.last_aux.q_heat / 1e6:.2f} MW, alarms {alarms(sim)}")
    assert not sim.disc.mft and min(lo) > 7.2e6
    assert sim.last_aux.q_heat == pytest.approx(10e6, rel=0.02)
    assert not sim.rejected


def test_manual_valves_and_bumpless_return():
    sim = make()
    sim.step({"reboiler_valve.manual_cmd": 0.5, "reboiler_drain.manual_cmd": 0.5})
    assert len(sim.rejected) == 2            # loops in auto
    sim.step({"loop.reboiler_pressure.mode": "manual", "loop.reboiler_level.mode": "manual"})
    sim.step({"reboiler_valve.manual_cmd": 0.5, "reboiler_drain.manual_cmd": 0.45})
    run(sim, 30)
    v = sim.last_obs.values
    assert v["reboiler_valve_pos"] == pytest.approx(0.5, abs=0.006)
    assert v["reboiler_drain_pos"] == pytest.approx(0.45, abs=0.006)
    sim.step({"loop.reboiler_pressure.mode": "auto", "loop.reboiler_level.mode": "auto"})
    sim.step()
    c = sim.commands
    print(f"after return to auto: supply {c.rb_cmd:.3f}, drain {c.rb_drain_x:.3f}")
    # one step of the pressure instrument (1 kPa) moves the valve by kp * 1000 = 0.01
    assert c.rb_cmd == pytest.approx(0.5, abs=0.02)
    assert c.rb_drain_x == pytest.approx(0.45, abs=0.01)


def test_heat_limit_action_lights_the_lamp():
    sim = make()
    sim.step({"reboiler.heat_limit_mw": 5.0})
    run(sim, 600)
    assert sim.last_aux.q_heat == pytest.approx(5e6, rel=0.03)
    assert sim.last_obs.indications["heat_limited"] is True
    assert sim.loop_state()["reboiler.heat_limit_mw"] == 5.0


def test_blocked_drain_alarms_then_trips():
    sim = make([(10.0, "reboiler_drain_restriction", {"cv_factor": 0.05})])
    assert run(sim, 900, lambda s: "RB_LVL_HI" in alarms(s))
    t1 = sim.t
    assert run(sim, 900, lambda s: not s.disc.reboiler_open)
    print(f"high level at {t1:.0f} s, trip at {sim.t:.0f} s, level "
          f"{sim.last_obs.values['reboiler_level']:.3f} m")
    sim.step({"reboiler.open": True})
    assert "RB_LVL_HIHI" in sim.rejected[-1].reason
    assert not sim.disc.mft and not sim.disc.turbine_trip


def test_high_pressure_trip_and_reset():
    """Supply valve sticks open, then the customer stops taking steam."""
    sim = make([(5.0, "actuator_stuck", {"target": "reboiler_valve"}),
                (10.0, "heat_demand_change", {"demand_factor": 0.0})])
    assert run(sim, 300, lambda s: not s.disc.reboiler_open)
    print(f"trip at {sim.t:.1f} s, heating pressure {sim.last_obs.values['heating_pressure']}, "
          f"first out {sim.engine.first_out[-3:] if hasattr(sim.engine, 'first_out') else ''}")
    assert "HEAT_P_HIHI" in alarms(sim)
    assert sim.last_obs.values["heating_pressure"] < 0.85e6
    assert not sim.disc.mft


def test_stuck_valve_keeps_its_position_through_a_trip():
    """Two valves in series: the trip valve shuts, the stuck one stays put."""
    sim = make([(5.0, "actuator_stuck", {"target": "reboiler_valve"})])
    run(sim, 10)
    x0 = sim.last_obs.values["reboiler_valve_pos"]
    sim.step({"reboiler.open": False})
    run(sim, 30)
    assert sim.last_aux.reboiler.m_steam == 0.0
    assert sim.last_obs.values["reboiler_valve_pos"] == x0 > 0.5
    sim.step({"reboiler.open": True})
    run(sim, 1)
    print(f"stuck at {x0:.3f}; reopened: {sim.last_aux.reboiler.m_steam:.2f} kg/s")
    assert sim.last_aux.reboiler.m_steam == pytest.approx(4.94, rel=0.03)


def test_trip_uses_its_own_transmitter():
    sim = make([(1.0, "sensor_fault", {"target": "heating_pressure", "kind": "stuck"}),
                (5.0, "heat_demand_change", {"demand_factor": 0.0})])
    assert run(sim, 600, lambda s: not s.disc.reboiler_open)
    print(f"instrument stuck at {sim.last_obs.values['heating_pressure']}, trip at {sim.t:.1f} s")
    assert sim.last_obs.values["heating_pressure"] < 0.61e6


@pytest.mark.parametrize("model", ["two_state", "astrom_bell"])
def test_losing_the_reboiler_does_not_trip_the_plant(model):
    sim = make([(10.0, "trip_reboiler", {"reason": "test"})], mw=66.0, model=model)
    hi = []
    run(sim, 600, lambda s: hi.append(s.last_obs.values["drum_pressure"]))
    print(f"{model}: highest drum pressure {max(hi) / 1e6:.2f} MPa, alarms {alarms(sim)}")
    assert not sim.disc.mft and not sim.disc.turbine_trip and not sim.disc.safety_open
    assert max(hi) < 8.4e6


def test_dead_bus_trips_the_reboiler_and_opening_is_refused():
    sim = make()
    sim.step({"trips.manual_turbine": True})
    assert not sim.disc.reboiler_open and sim.last_obs.indications["reboiler_open"] is False
    sim.step({"reboiler.open": True})
    assert "bus deenergized" in sim.rejected[-1].reason


def _signs(events, seconds=1200):
    ref, sim = make(), make(events)
    run(ref, seconds)
    run(sim, seconds)
    return ref.last_obs.values, sim.last_obs.values, sim


def test_fouling_shows_as_tube_pressure():
    a, b, _ = _signs([(10.0, "reboiler_fouling", {"ua_factor": 0.6, "ramp_s": 300.0})])
    print({k: (a[k], b[k]) for k in ("reboiler_tube_pressure", "reboiler_steam_flow",
                                     "heating_pressure")})
    assert b["reboiler_tube_pressure"] > a["reboiler_tube_pressure"] + 0.15e6
    assert b["reboiler_steam_flow"] == pytest.approx(a["reboiler_steam_flow"], abs=0.15)
    assert b["heating_pressure"] == pytest.approx(a["heating_pressure"], abs=3e3)


def test_drain_restriction_shows_as_drain_valve_position():
    a, b, _ = _signs([(10.0, "reboiler_drain_restriction", {"cv_factor": 0.7})])
    print({k: (a[k], b[k]) for k in ("reboiler_drain_pos", "reboiler_level")})
    assert b["reboiler_drain_pos"] == pytest.approx(a["reboiler_drain_pos"] / 0.7, abs=0.02)
    assert b["reboiler_level"] == pytest.approx(a["reboiler_level"], abs=0.01)


def test_tube_leak_loses_plant_water():
    a, b, sim = _signs([(10.0, "reboiler_tube_leak", {"m_dot_design": 0.5})])
    rep = sim.audit()
    print({k: (a[k], b[k]) for k in ("hotwell_level", "reboiler_drain_pos")},
          f"lost {rep.mass_other_integrated:.0f} kg, drift {rep.mass_drift_frac:.1e}")
    assert rep.mass_other_integrated == pytest.approx(0.5 * 1190, rel=0.05)
    assert abs(rep.mass_drift_frac) < 1e-5
    assert b["hotwell_level"] < a["hotwell_level"] - 0.02


@pytest.mark.parametrize("event", [
    ("reboiler_fouling", {"ua_factor": 0.5}), ("reboiler_tube_leak", {"m_dot_design": 0.1}),
    ("reboiler_drain_restriction", {"cv_factor": 0.5}), ("trip_reboiler", {}),
    ("heat_demand_change", {"demand_factor": 0.5}),
    ("actuator_stuck", {"target": "reboiler_valve"}),
    ("sensor_fault", {"target": "heating_flow", "kind": "stuck"})])
def test_a_plant_without_the_reboiler_refuses_its_faults(event):
    with pytest.raises(ValueError, match="no reboiler|no instrument"):
        make([(1.0, *event)], on=False)


def test_scenario_file_with_reboiler_events(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_text("""name: cold_day
seed: 1
init: {load_mw: 50, start_hour: 6}
daily_outdoor: [[0, -10], [15, 5], [24, -10]]
events:
  - {t: 10, type: reboiler_fouling, ua_factor: 0.8, ramp_s: 60}
  - {t: 20, type: trip_reboiler, reason: test}
end: {max_t: 30}
""")
    sc = load_scenario(p)
    assert sc.outdoor_at(0.0) == pytest.approx(263.15)
    p.write_text(p.read_text().replace("[24, -10]", "[24, -9]"))
    with pytest.raises(ValueError, match="daily_outdoor"):
        load_scenario(p)
    p.write_text(p.read_text().replace("[24, -9]", "[24, -10]").replace("0.8", "0.0"))
    with pytest.raises(ValueError, match="ua_factor"):
        load_scenario(p)


def test_nop06_puts_it_back_in_service():
    assert "NOP-06" not in load_procedures()
    sim = make([(5.0, "trip_reboiler", {"reason": "test"})])
    r = ProcedureRunner(load_procedures(options=sim.options))
    rec = ActionRecorder(sim)
    lo = []
    drive(sim, 200.0, runner=r, recorder=rec)
    r.start("NOP-06", None, sim.t)
    for _ in range(round(1800 / sim.dt)):
        drive(sim, sim.t + sim.dt, runner=r, recorder=rec)
        lo.append(sim.last_obs.values["drum_pressure"])
    print("\n".join(f"{e.t:7.1f} {e.step_id:14s} {e.outcome}" for e in r.log))
    print(f"lowest drum pressure {min(lo) / 1e6:.2f} MPa, heat {sim.last_aux.q_heat / 1e6:.2f} MW")
    assert r.log[-1].outcome == "completed"
    assert sim.last_aux.q_heat == pytest.approx(10e6, rel=0.01)
    assert not sim.rejected and alarms(sim) == set()
    twin = Simulator(sim.cfg, scenario=rec.to_scenario())
    twin.initialize_steady_state(60.0)
    while twin.t < sim.t - 1e-9:
        twin.step()
    assert twin.observation_hash == sim.observation_hash
