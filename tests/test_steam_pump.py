"""The optional steam drive of FP-2 (docs/design/steam-pump.md)."""
import math

import pytest

from hotwell.actions import OPTIONAL_ACTIONS
from hotwell.components.pumps import G
from hotwell.components.steam_pump import SteamPumpParams
from hotwell.plant import load_config
from hotwell.procedures import ProcedureRunner, load_procedures
from hotwell.protection.tables import load_protection_table
from hotwell.recorder import drive
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import Simulator

MODELS = ("two_state", "astrom_bell")
OPT = ("steam_pump",)


def make(events=(), mw=60.0, model="two_state", on=True, reboiler=False):
    cfg = load_config()
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    cfg["steam_pump"]["enabled"] = on
    cfg["reboiler"].update(enabled=reboiler, t_outdoor=258.15)
    evs = tuple(ScenarioEvent(t, k, p) for t, k, p in events)
    sim = Simulator(cfg, scenario=Scenario("sp", 3, mw, "islanded", evs, 1e6))
    sim.initialize_steady_state(mw)
    return sim


def run(sim, seconds, each=None):
    for _ in range(round(seconds / sim.dt)):
        obs = sim.step()
        assert sim.envelope_exit is None, sim.envelope_exit
        if each is not None:
            each(sim)
        if obs.plant_dead:
            break
    return sim


def on_steam(**kw):
    """FP-2 alone, settled."""
    sim = make(**kw)
    sim.step({"fp2.start": True})
    run(sim, 60)
    sim.step({"fp1.stop": True})
    run(sim, 340)
    assert not sim.rejected
    return sim


def alarms(sim):
    return {a for a, _ in sim.last_obs.alarms}


# ------------------------------------------------------------------ the drive alone

def test_ideal_work_from_steam_tables():
    """8 MPa saturated steam to 0.15 MPa at constant entropy. Table values: h 2758.0,
    s 5.7432; at 0.15 MPa h_f 467.1, h_fg 2226.5, s_f 1.4336, s_fg 5.7897."""
    want = 2758.0 - (467.1 + (5.7432 - 1.4336) / 5.7897 * 2226.5)
    got = make().plant.steam_drive.ideal_work(8.0e6) / 1e3
    print(f"\nideal work {got:.1f} kJ/kg, from tables {want:.1f}")
    assert got == pytest.approx(want, rel=5e-3)


def test_rated_point_balances_and_energy_is_conserved():
    d = make().plant.steam_drive
    y = [0.0] * 60
    y[d.i_s], y[d.valve.i_x] = 1.0, d.p.x_design
    h_in = 2.758e6
    f = d.flows(y, 8.0e6, h_in, True)
    print(f"\nrated: water {d.p_water / 1e3:.0f} kW, shaft {d.p_shaft / 1e3:.0f} kW, steam "
          f"{f.m_steam:.2f} kg/s, exhaust {f.h_exh / 1e3:.0f} kJ/kg")
    assert f.torque == pytest.approx(d.load_torque(1.0, d.p_water), rel=1e-9)
    assert f.power == pytest.approx(d.p_water / 0.86 * 1.02, rel=1e-9)
    assert f.m_steam * (h_in - f.h_exh) == pytest.approx(f.power, rel=1e-9)


def test_torque_falls_in_a_straight_line_from_twice_rated():
    d = make().plant.steam_drive
    y = [0.0] * 60
    y[d.valve.i_x] = d.p.x_design
    t = []
    for s in (0.0, 0.5, 1.0, 1.5, 2.0, 2.5):
        y[d.i_s] = s
        t.append(d.flows(y, 8.0e6, 2.758e6, True).torque)
    print("\ntorque at 0, 0.5 ... 2.5 of rated speed:", [round(v, 3) for v in t])
    assert t == pytest.approx([2 * t[2], 1.5 * t[2], t[2], 0.5 * t[2], 0.0, 0.0])
    assert d.flows(y, 8.0e6, 2.758e6, False).m_steam == 0.0


def test_pump_efficiency_matches_the_electric_pump():
    """Same pump, two drives: shaft power must stay below what the motor draws."""
    sim = make()
    motor = sim.cfg["pumps"]["feed"]["p_motor_rated"]
    eff = sim.plant.steam_drive.p_shaft / motor
    print(f"\nshaft {sim.plant.steam_drive.p_shaft / 1e3:.0f} kW of {motor / 1e3:.0f} kW "
          f"at the motor: motor efficiency {eff:.3f}")
    assert 0.93 < eff < 0.97


@pytest.mark.parametrize("change", [{"eta_drive": 0.0}, {"eta_pump": 1.2}, {"t_acc": math.nan},
                                    {"enabled": 1}, {"idle": True}])
def test_bad_parameters_are_refused(change):
    with pytest.raises(ValueError, match="steam_pump"):
        SteamPumpParams.from_config({**load_config()["steam_pump"], **change})


# ------------------------------------------------------------------ in the plant

def test_equipment_brings_its_own_lists_and_nothing_else_changes():
    base = {c.id for c in load_protection_table().conditions}
    assert {c.id for c in load_protection_table(options=OPT).conditions} - base \
        == {"FP2_OVERSPEED", "FP2_STEAM_LO"}
    off = make(on=False)
    for spec in OPTIONAL_ACTIONS["steam_pump"]:
        off.step({spec.key: {"float": 1.0, "str": "auto"}[spec.kind]})
    assert len(off.rejected) == 3
    on = make()
    assert "fp2_speed" in on.last_obs.values and "fp2_speed" not in off.last_obs.values


@pytest.mark.parametrize("model", MODELS)
def test_at_rest_the_plant_is_the_standard_one(model):
    a, b = make(model=model), make(model=model, on=False)
    run(a, 60)
    run(b, 60)
    names = b.plant.registry.names()
    worst = max(abs(a.y[a.plant.registry.index(n)] - b.y[b.plant.registry.index(n)]) / s
                for n, s in zip(names, b.plant.registry.spans(), strict=True))
    print(f"\n{model}: largest state difference after 60 s {worst:.1e} of span")
    assert worst < 1e-6


@pytest.mark.parametrize("model", MODELS)
def test_start_swap_and_steady_running(model):
    ref, sim = run(make(model=model), 10), make(model=model)
    lo = []
    sim.step({"fp2.start": True})
    t_run = None
    for _ in range(1200):
        obs = sim.step()
        lo.append(obs.values["drum_pressure"])
        if t_run is None and obs.indications["fp2_running"]:
            t_run = sim.t
    sim.step({"fp1.stop": True})
    run(sim, 540, lambda s: lo.append(s.last_obs.values["drum_pressure"]))
    a, r = sim.last_aux, ref.last_aux
    d = a.fp2_drive
    print(f"\n{model}: run lamp after {t_run:.0f} s, drum pressure from {min(lo) / 1e6:.2f} MPa; "
          f"alone: speed {sim.last_obs.values['fp2_speed']:.3f}, steam {d.m_steam:.2f} kg/s, "
          f"pegging {r.m_peg:.2f} -> {a.m_peg:.2f}, station service "
          f"{r.p_station_service / 1e6:.2f} -> {a.p_station_service / 1e6:.2f} MW, firing "
          f"{r.q_fire / 1e6:.1f} -> {a.q_fire / 1e6:.1f} MW, load {a.p_elec / 1e6:.2f} MW")
    assert 15.0 < t_run < 30.0
    assert sim.last_obs.values["fp2_speed"] == pytest.approx(1.0, abs=0.003)
    assert sim.last_obs.values["fp2_current"] == 0.0
    assert 2.5 < d.m_steam < 3.5 and a.m_peg < r.m_peg - 2.0
    assert a.p_station_service < 0.1e6
    assert alarms(sim) == set() and min(lo) > 7.2e6 and not sim.disc.mft


@pytest.mark.parametrize("model", MODELS)
def test_energy_and_mass_balance_with_reboiler_too(model):
    sim = on_steam(model=model, reboiler=True)
    run(sim, 600)
    rep = sim.audit()
    print(f"\n{model}: energy residual {rep.energy_residual_frac:.1e}, mass drift "
          f"{rep.mass_drift_frac:.1e}")
    assert abs(rep.energy_residual_frac) < 6e-3      # not fully settled
    assert abs(rep.mass_drift_frac) < 1e-6
    a = sim.last_aux
    assert a.m_fw == pytest.approx(a.m_throttle + a.m_peg + a.reboiler.m_steam
                                   + a.fp2_drive.m_steam, rel=0.02)


def test_lower_speed_saves_steam_and_opens_the_feed_valve():
    sim = on_steam()
    v0 = dict(sim.last_obs.values)
    sim.step({"fp2.speed": 0.98})
    run(sim, 400)
    v = sim.last_obs.values
    print("\n" + "; ".join(f"{k} {v0[k]:.3f} -> {v[k]:.3f}" for k in
                           ("fp2_speed", "fp2_steam_flow", "fw_valve_pos", "drum_level")))
    assert v["fp2_speed"] == pytest.approx(0.98, abs=0.003)
    assert v["fp2_steam_flow"] < v0["fp2_steam_flow"] - 0.05
    assert v["fw_valve_pos"] > v0["fw_valve_pos"] + 0.03
    assert abs(v["drum_level"]) < 0.02


def test_too_low_a_speed_cannot_feed_the_drum():
    """Head falls with the square of speed: at 60 MW and 95 % the feed valve is wide open
    and the drum still empties."""
    sim = on_steam()
    sim.step({"fp2.speed": 0.95})
    run(sim, 300)
    v = sim.last_obs.values
    print(f"\nfeed valve {v['fw_valve_pos']:.2f}, feed {v['feed_flow']:.1f} kg/s, level "
          f"{v['drum_level']:.3f} m")
    assert v["fw_valve_pos"] > 0.98 and v["drum_level"] < -0.05


@pytest.mark.parametrize("model", MODELS)
def test_blackout_the_pump_feeds_until_water_or_steam_runs_out(model):
    sim = on_steam(model=model)
    t0, m0 = sim.t, sim.plant.drum.mass(sim.y.tolist())
    sim.step({"trips.manual_turbine": True})
    assert sim.disc.pump_modes["fp2"] == "running" and sim.disc.pump_modes["cp1"] == "tripped"
    assert not sim.last_obs.plant_dead
    fed, vented = [], []
    run(sim, 1500, lambda s: (fed.append(s.last_aux.m_fw * s.dt),
                              vented.append(s.last_aux.m_da_vent * s.dt)))
    rep = sim.audit()
    print(f"\n{model}: ran {sim.t - t0:.0f} s, fed {sum(fed):.0f} kg, vented {sum(vented):.0f} kg, "
          f"drum {m0:.0f} -> {sim.plant.drum.mass(sim.y.tolist()):.0f} kg, "
          f"{sim.last_aux.p_drum / 1e6:.2f} MPa, stopped by {sim.disc.pump_trip_reason['fp2']}, "
          f"mass drift {rep.mass_drift_frac:.1e}")
    assert sim.last_obs.plant_dead
    assert sim.disc.pump_trip_reason["fp2"] in ("FP2_STEAM_LO", "FP2_SUCTION")
    assert sim.t - t0 > 200.0 and sum(fed) > 1000.0 and sum(vented) > 100.0
    assert rep.mass_other_integrated == pytest.approx(sum(vented), rel=0.01)
    assert abs(rep.mass_drift_frac) < 1e-6


def test_a_dead_bus_cannot_be_reset():
    sim = on_steam()
    sim.step({"trips.manual_turbine": True})
    run(sim, 2)
    sim.step({"trips.reset": True})
    sim.step({"fp1.start": True})
    print("\n", [r.reason for r in sim.rejected])
    assert sim.disc.turbine_trip and sim.disc.mft and not sim.disc.breaker_closed
    assert sim.disc.pump_modes["fp1"] != "starting"


def test_blackout_with_fp2_at_rest_ends_the_run_as_before():
    sim = make()
    sim.step({"trips.manual_turbine": True})
    assert sim.last_obs.plant_dead


def test_overspeed_trips_on_its_own_transmitter():
    sim = on_steam()
    sim.step({"loop.fp2_speed.mode": "manual"})
    sim.step({"fp2_valve.manual_cmd": 1.0})
    top = []
    for _ in range(600):
        sim.step()
        top.append(sim.y[sim.plant.pumps["fp2"].i_s])
        if sim.disc.pump_modes["fp2"] == "tripped":
            break
    print(f"\nhighest speed {max(top):.3f}, {sim.disc.pump_trip_reason}")
    assert sim.disc.pump_trip_reason["fp2"] == "FP2_OVERSPEED"
    run(sim, 1)
    assert sim.last_aux.fp2_drive.m_steam == 0.0
    sim.step({"fp2.start": True})
    assert "tripped" in sim.rejected[-1].reason


def test_a_speed_instrument_reading_low_overspeeds_the_pump():
    """The controller follows the instrument; the trip has its own transmitter."""
    sim = on_steam(events=[(450.0, "sensor_fault", {
        "target": "fp2_speed", "kind": "drift", "rate": -2.0e-3, "max_bias": 0.5})])
    run(sim, 200)
    print(f"\n{sim.disc.pump_trip_reason}, instrument {sim.last_obs.values['fp2_speed']:.3f} "
          f"at t = {sim.t:.0f} s")
    assert sim.disc.pump_trip_reason.get("fp2") == "FP2_OVERSPEED"


def test_low_steam_pressure_blocks_a_start_until_reset():
    sim = make()
    sim.engine.states["FP2_STEAM_LO"].latched = True
    sim.step({"fp2.start": True})
    assert "FP2_STEAM_LO" in sim.rejected[-1].reason
    sim.step({"trips.reset": True})
    sim.step({"fp2.start": True})
    assert sim.disc.pump_modes["fp2"] == "starting"


def test_manual_and_bumpless_return():
    sim = on_steam()
    sim.step({"fp2_valve.manual_cmd": 0.6})
    assert "auto" in sim.rejected[-1].reason
    x0 = sim.control.fp2.pi.output
    sim.step({"loop.fp2_speed.mode": "manual"})
    sim.step({"fp2_valve.manual_cmd": x0})
    run(sim, 20)
    sim.step({"loop.fp2_speed.mode": "auto"})
    sim.step()
    assert sim.commands.fp2_cmd == pytest.approx(x0, abs=0.02)


def test_a_worn_drive_shows_as_more_steam_for_the_same_speed():
    a = on_steam()
    b = on_steam(events=[(200.0, "steam_pump_wear", {"eta_factor": 0.85, "ramp_s": 60.0})])
    va, vb = a.last_obs.values, b.last_obs.values
    print("\n", {k: (round(va[k], 3), round(vb[k], 3)) for k in
                 ("fp2_speed", "fp2_steam_flow", "fp2_valve_pos", "feed_flow")})
    assert vb["fp2_steam_flow"] == pytest.approx(va["fp2_steam_flow"] / 0.85, rel=0.03)
    assert vb["fp2_speed"] == pytest.approx(va["fp2_speed"], abs=0.003)


def test_stuck_steam_valve_and_a_large_load_reduction_reach_overspeed():
    sim = on_steam(events=[(405.0, "actuator_stuck", {"target": "fp2_valve"}),
                           (410.0, "set_load", {"target": "nonvital", "p0": 15e6,
                                                "ramp_s": 60.0})])
    x0 = sim.last_obs.values["fp2_valve_pos"]
    run(sim, 100)
    v = sim.last_obs.values
    print(f"\nafter 100 s: valve {x0:.3f} -> {v['fp2_valve_pos']:.3f}, speed {v['fp2_speed']:.3f}")
    assert v["fp2_valve_pos"] == pytest.approx(x0, abs=0.006) and v["fp2_speed"] > 1.03
    run(sim, 200)
    assert sim.disc.pump_trip_reason["fp2"] == "FP2_OVERSPEED"


@pytest.mark.parametrize("ev", [("steam_pump_wear", {"eta_factor": 0.9}),
                                ("actuator_stuck", {"target": "fp2_valve"})])
def test_a_plant_with_two_motors_refuses_the_faults(ev):
    with pytest.raises(ValueError, match="no steam_pump"):
        make([(1.0, *ev)], on=False)


@pytest.mark.parametrize("a, b", [("fp1", "fp2"), ("fp2", "fp1")])
def test_nop02_swaps_in_both_directions(a, b):
    sim = make() if a == "fp1" else on_steam()
    r = ProcedureRunner(load_procedures(options=sim.options))
    r.start("NOP-02", {"from": a, "to": b}, sim.t)
    drive(sim, sim.t + 300.0, runner=r)
    print("\n" + "\n".join(f"{e.t:7.1f} {e.step_id:14s} {e.outcome}" for e in r.log))
    assert r.log[-1].outcome == "completed" and not sim.rejected
    assert sim.disc.pump_modes[a] == "stopped" and sim.disc.pump_modes[b] == "running"


def test_water_power_uses_the_pumps_own_flow():
    """Parallel running: the drive carries FP-2's share, not the total."""
    sim = make()
    sim.step({"fp2.start": True})
    run(sim, 200)
    a, d = sim.last_aux, sim.plant.steam_drive
    q = a.feed_flow.q[1]
    p_w = sim.plant.deaerator.rho * G * a.feed_flow.head * q
    print(f"\nFP-2 carries {q / a.feed_flow.q_total:.2f} of the flow; steam "
          f"{a.fp2_drive.m_steam:.2f} kg/s")
    assert 0.3 < q / a.feed_flow.q_total < 0.7
    assert a.fp2_drive.torque == pytest.approx(d.load_torque(sim.y[d.i_s], p_w), rel=0.02)
