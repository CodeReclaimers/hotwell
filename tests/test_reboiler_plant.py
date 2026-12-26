"""The optional reboiler in the plant (docs/design/reboiler.md): balances, controls
and disturbances, in both drum models."""
import copy

import numpy as np
import pytest

from hotwell.plant import load_config
from hotwell.scenario import Scenario
from hotwell.simulator import Simulator

COLD, MILD = 258.15, 288.15      # full demand, none


def config(model="two_state", t_out=COLD, enabled=True):
    cfg = load_config()
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    cfg["reboiler"].update(enabled=enabled, t_outdoor=t_out)
    return cfg


def make(mw, model="two_state", t_out=COLD, **kw):
    sim = Simulator(config(model, t_out), seed=1, **kw)
    sim.initialize_steady_state(mw)
    return sim


def run(sim, seconds, each=None):
    for _ in range(round(seconds / sim.dt)):
        obs = sim.step()
        if each is not None:
            each(sim)
        assert sim.envelope_exit is None, sim.envelope_exit
        if obs.plant_dead:
            break
    return sim


@pytest.mark.parametrize("model", ["two_state", "astrom_bell"])
@pytest.mark.parametrize("mw", [36.0, 60.0, 66.0])
def test_starts_in_balance_at_full_heat(model, mw):
    sim, ref = make(mw, model), make(mw, model, t_out=MILD)
    a, b, rep = sim.last_aux, ref.last_aux, sim.audit()
    rb = a.reboiler
    print(f"{model} {mw:.0f} MW: main steam {rb.m_steam:.3f} kg/s, pegging {b.m_peg:.3f} -> "
          f"{a.m_peg:.3f}, feed {b.m_fw:.2f} -> {a.m_fw:.2f}, firing {b.q_fire / 1e6:.3f} -> "
          f"{a.q_fire / 1e6:.3f} MW, energy residual {rep.energy_residual_frac:.1e}")
    assert a.p_elec == pytest.approx(mw * 1e6, rel=1e-6)
    assert a.q_heat == pytest.approx(10e6, rel=1e-6)
    assert a.q_fire - b.q_fire == pytest.approx(10e6, rel=1e-4)   # all of it is firing
    assert a.m_fw == pytest.approx(a.m_throttle + a.m_peg + rb.m_steam, rel=1e-6)
    assert a.m_peg < b.m_peg                                      # hot drains help
    assert abs(rep.energy_residual_frac) < 1e-6


@pytest.mark.parametrize("model", ["two_state", "astrom_bell"])
def test_steady_start_does_not_drift(model):
    sim = make(60.0, model)
    y0 = sim.y.copy()
    run(sim, 300.0)
    d = np.abs(sim.y - y0) / sim.plant.registry.spans()
    names = sim.plant.registry.names()
    k = int(np.argmax(d))
    print(f"{model}: largest drift in 300 s {d[k]:.2e} of span ({names[k]}); "
          f"mass {sim.audit().mass_drift_frac:.1e}")
    assert d[k] < 2e-3
    assert abs(sim.audit().mass_drift_frac) < 1e-9


def test_no_heat_demand_draws_no_steam():
    sim = make(60.0, t_out=MILD)
    run(sim, 60.0)
    v = sim.last_obs.values
    print({k: v[k] for k in ("reboiler_steam_flow", "heating_flow", "heating_pressure")})
    assert v["reboiler_steam_flow"] == 0.0 and v["heating_flow"] == 0.0


def test_mass_closes_with_a_leak_and_a_vent():
    """The leak leaves the cycle; stopping the condensate makes the deaerator vent."""
    sim = make(60.0)
    sim.disc.reboiler_leak = 0.5
    run(sim, 60.0)
    sim._trip_pump("cp1", "test")
    vented = []
    run(sim, 40.0, lambda s: vented.append(s.last_aux.m_da_vent))
    rep = sim.audit()
    print(f"left by leak and vent {rep.mass_other_integrated:.2f} kg, largest vent "
          f"{max(vented):.3f} kg/s, drift {rep.mass_drift_frac:.2e}")
    assert max(vented) > 0.1
    assert rep.mass_other_integrated > 30.0
    assert abs(rep.mass_drift_frac) < 1e-6


def test_deaerator_balance_with_drains():
    da = make(60.0).plant.deaerator
    hc, hd, hg = 163e3, 736e3, 2758e3
    for mc, md in ((77.0, 0.0), (77.0, 5.0), (0.0, 5.0), (2.0, 5.0)):
        peg, vent = da.pegging_and_vent(mc, hc, md, hd, 8e6, hg)
        out = (mc + md + peg - vent) * da.h_fw + vent * da.h_vent
        got = mc * hc + md * hd + peg * hg
        print(f"condensate {mc}, drains {md}: pegging {peg:.3f}, vent {vent:.3f} kg/s, "
              f"heat in - out {got - out:.2e} W")
        assert got == pytest.approx(out, rel=1e-12)
        assert peg == 0.0 or vent == 0.0
    assert da.pegging_and_vent(77.0, hc, 0.0, hd, 8e6, hg)[0] == da.m_pegging(77.0, hc, 8e6, hg)


def step_demand(sim, factor):
    sim.disc.heat_demand_factor = factor


@pytest.mark.parametrize("model", ["two_state", "astrom_bell"])
@pytest.mark.parametrize("mw", [36.0, 66.0])
@pytest.mark.parametrize("factor", [(1.0, 0.0), (0.0, 1.0)], ids=["lose_heat", "gain_heat"])
def test_sudden_demand_change_trips_nothing(model, mw, factor):
    """All 10 MW lost or gained at once. The heating pressure must stay below the
    tube limit and the electrical side must not notice."""
    sim = Simulator(config(model), seed=1)
    step_demand(sim, factor[0])
    sim.initialize_steady_state(mw)
    step_demand(sim, factor[1])
    t = {k: [] for k in ("p", "lev", "ph", "f", "rl")}

    def each(s):
        v = s.last_obs.values
        for k, n in (("p", "drum_pressure"), ("lev", "drum_level"), ("ph", "heating_pressure"),
                     ("f", "frequency"), ("rl", "reboiler_level")):
            t[k].append(v[n])
    run(sim, 600.0, each)
    print(f"{model} {mw:.0f} MW {factor}: drum {min(t['p']) / 1e6:.2f}-{max(t['p']) / 1e6:.2f} "
          f"MPa, level {min(t['lev']) * 1e3:.0f}..{max(t['lev']) * 1e3:.0f} mm, heating "
          f"{min(t['ph']) / 1e6:.3f}-{max(t['ph']) / 1e6:.3f} MPa, f {min(t['f']):.2f}-"
          f"{max(t['f']):.2f} Hz, tank {min(t['rl']):.3f}-{max(t['rl']):.3f} m; "
          f"alarms {sim.last_obs.alarms}")
    assert not sim.disc.mft and not sim.disc.turbine_trip and not sim.disc.safety_open
    assert max(t["p"]) < 8.4e6 and min(t["p"]) > 7.2e6
    assert max(abs(x) for x in t["lev"]) < 0.15
    assert max(t["ph"]) < 0.8e6 and min(t["ph"]) > 0.45e6
    assert max(abs(x - 60.0) for x in t["f"]) < 0.3
    assert max(t["rl"]) < 0.8
    if factor[1] > 0.0:
        assert abs(t["ph"][-1] - 0.6e6) < 5e3
    else:       # nobody draws steam, so nothing cools the shell: shut in and constant
        assert sim.last_aux.reboiler.m_steam < 1e-6
        assert t["ph"][-1] == t["ph"][-6000]


@pytest.mark.parametrize("model", ["two_state", "astrom_bell"])
def test_heat_is_cut_before_electricity(model):
    """A burner fault growing over 10 minutes leaves too little heat for both. The
    limiter must shed heating and hold drum pressure above the low alarm, with the
    electrical load carried. (An instant loss of the same size dips lower whatever is
    done with the heating: the fire answers too slowly.)"""
    out = {}
    for limited in (True, False):
        cfg = config(model)
        if not limited:
            cfg["control"]["reboiler_limiter"] = {"p_start": 2.0e6, "p_shut": 1.0e6}
        sim = Simulator(cfg, seed=1)
        sim.initialize_steady_state(60.0)
        # 206.8 MW at most; both need 209.6
        sim.fault_driver.apply("firing_degrade", {"eta_factor": 0.83, "ramp_s": 600.0}, 0.0, {})
        p, heat = [], []
        for _ in range(round(2400 / sim.dt)):
            obs = sim.step()
            p.append(obs.values["drum_pressure"])
            heat.append(sim.last_aux.q_heat)
            if obs.plant_dead or sim.envelope_exit:
                break
        out[limited] = (min(p), heat[-1], obs.values["mw_out"])
        print(f"{model} limiter {limited}: lowest drum pressure {min(p) / 1e6:.2f} MPa, heat at "
              f"end {heat[-1] / 1e6:.2f} MW, generator {obs.values['mw_out'] / 1e6:.1f} MW, "
              f"held by {sim.control.reboiler.limited_by!r}")
    assert out[True][0] > 7.2e6
    assert out[True][1] < 9.5e6
    assert out[True][2] > 59e6
    assert out[False][0] < out[True][0]


def test_limit_of_heat_first():
    """An instant loss of the same heat dips below the low alarm even with the
    heating cut: recorded so the design note's statement stays true."""
    sim = make(60.0)
    sim.disc.eta_factor = 0.83
    p, x = [], []
    run(sim, 300.0, lambda s: (p.append(s.last_obs.values["drum_pressure"]),
                               x.append(s.last_obs.values["reboiler_valve_pos"])))
    print(f"lowest drum pressure {min(p) / 1e6:.2f} MPa, supply valve down to {min(x):.3f}")
    assert min(x) < 0.01
    assert 6.5e6 < min(p) < 7.2e6


def test_operator_heat_limit():
    sim = make(60.0)
    sim.control.reboiler.heat_limit = 4e6
    run(sim, 900.0)
    q = sim.last_aux.q_heat
    print(f"limit 4 MW: heat {q / 1e6:.3f} MW at {sim.last_obs.values['heating_pressure']:.3g} Pa, "
          f"held by {sim.control.reboiler.limited_by!r}")
    assert q == pytest.approx(4e6, rel=0.05)
    sim.control.reboiler.heat_limit = float("inf")
    top = []
    run(sim, 600.0, lambda s: top.append(s.last_obs.values["heating_pressure"]))
    print(f"limit lifted: heat {sim.last_aux.q_heat / 1e6:.3f} MW, highest pressure "
          f"{max(top) / 1e6:.3f} MPa")
    assert sim.last_aux.q_heat == pytest.approx(10e6, rel=0.01)
    assert max(top) < 0.7e6


def scenario(**kw):
    d = dict(name="w", seed=1, load_mw=50.0, mode="islanded", events=(), max_t=60.0)
    return Scenario(**{**d, **kw})


def test_outdoor_temperature_sets_the_demand():
    curve = ((0.0, -15.0), (12.0, 15.0), (24.0, -15.0))
    for hour, want in ((0.0, 10e6), (6.0, 5e6), (12.0, 0.0), (18.0, 5e6)):
        sim = Simulator(config(), scenario=scenario(start_hour=hour, daily_outdoor=curve))
        sim.initialize_steady_state(50.0)
        got = sim.disc.q_heat_demand
        print(f"{hour:4.1f} h: {sim.outdoor - 273.15:6.1f} C -> {got / 1e6:.2f} MW")
        assert got == pytest.approx(want, abs=1.0)
        assert sim.last_aux.q_heat == pytest.approx(want, abs=1e2)


def test_outdoor_curve_needs_a_reboiler():
    curve = ((0.0, 0.0), (24.0, 0.0))
    with pytest.raises(ValueError, match="no reboiler"):
        Simulator(config(enabled=False), scenario=scenario(daily_outdoor=curve))


def test_disabled_or_absent_section_is_the_same_plant():
    a = Simulator(config(enabled=False), seed=3)
    cfg = config()
    del cfg["reboiler"]
    b = Simulator(cfg, seed=3)
    for s in (a, b):
        s.initialize_steady_state(55.0)
        run(s, 5.0)
    assert a.state_history_hash == b.state_history_hash
    assert a.observation_hash == b.observation_hash


def test_copy_of_a_running_plant_continues_identically():
    sim = make(60.0)
    run(sim, 5.0)
    twin = copy.deepcopy(sim, {id(h): h.copy() for h in (sim._hash, sim._obs_hash)})
    run(sim, 5.0)
    run(twin, 5.0)
    assert sim.observation_hash == twin.observation_hash
