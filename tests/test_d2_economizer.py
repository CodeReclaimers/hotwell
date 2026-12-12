"""D2 — optional economizer (closure-economizer study, DESIGN.md P5/P6).

One state, the outlet specific enthalpy h_e [J/kg], between the feed pumps and
the drum. It takes a fixed share phi of the effective firing heat:

    Q_eco = phi * q_fire
    M_eff * dh_e/dt = Q_eco - m_fw * (h_e - h_DA)
    the drum receives (q_fire - Q_eco, m_fw, h_e)

phi is fixed at design so that the steady outlet is h_e0 = h_f(p0) - dh_sub_design
(40 K approach by default). Absent (no `economizer:` section) and present with
`enabled: false` must both be bit-identical to the plant without the component.

Every test prints its measured values next to the expectation.
"""
import math
import types

import pytest

from hotwell import data
from hotwell import steam_properties as sp
from hotwell.plant import load_config
from hotwell.scenario import Scenario, ScenarioEvent, load_scenario
from hotwell.simulator import Simulator

from test_golden_hashes import FIDELITIES, GOLDEN

LOADS = (36.0, 45.0, 60.0)
#: DESIGN.md section 4 defaults
DESIGN_SECTION = {"enabled": False, "dh_sub_design": 2.06547e5, "m_eff": 39554.5,
                  "m_water": 28.0e3}


def _cfg(fidelity: str, eco: str) -> dict:
    """eco: 'absent' (section deleted), 'disabled' (baseline section, enabled: false),
    'enabled' (baseline section with enabled: true)."""
    cfg = load_config()
    model, three_element = FIDELITIES[fidelity]
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    if eco == "absent":
        cfg.pop("economizer", None)
    elif eco == "disabled":
        cfg["economizer"]["enabled"] = False
    elif eco == "enabled":
        cfg["economizer"]["enabled"] = True
    else:
        raise ValueError(eco)
    return cfg


def _steady(fidelity: str, eco: str, load_mw: float, cfg_edit=None) -> Simulator:
    cfg = _cfg(fidelity, eco)
    if cfg_edit is not None:
        cfg_edit(cfg)
    sim = Simulator(cfg, seed=0)
    sim.initialize_steady_state(load_mw)
    return sim


# ------------------------------------------------------------ configuration

def test_baseline_section_is_present_and_disabled():
    sec = load_config().get("economizer")
    print(f"\nbaseline economizer section: {sec}\nDESIGN.md section 4:          {DESIGN_SECTION}")
    assert sec == DESIGN_SECTION
    assert sec["enabled"] is False


@pytest.mark.parametrize(("edit", "exc", "word"), [
    (lambda s: s.update(economiser_typo=1.0), TypeError, "economiser_typo"),
    (lambda s: s.pop("m_eff"), TypeError, "m_eff"),
    (lambda s: s.pop("enabled"), TypeError, "enabled"),
    (lambda s: s.update(enabled="yes"), ValueError, "enabled"),
    (lambda s: s.update(m_eff="4e4"), ValueError, "m_eff"),
    (lambda s: s.update(m_eff=0.0), ValueError, "m_eff"),
    (lambda s: s.update(dh_sub_design=0.0), ValueError, "dh_sub_design"),
    (lambda s: s.update(m_water=5.0e4), ValueError, "m_water"),
    (lambda s: s.update(m_water=-1.0), ValueError, "m_water"),
], ids=["unknown", "missing_m_eff", "missing_enabled", "enabled_str", "m_eff_str",
        "m_eff_zero", "dh_zero", "m_water_gt_m_eff", "m_water_neg"])
@pytest.mark.parametrize("enabled", [False, True], ids=["disabled", "enabled"])
def test_bad_config_raises_even_when_disabled(edit, exc, word, enabled):
    cfg = load_config()
    cfg["economizer"]["enabled"] = enabled
    edit(cfg["economizer"])
    with pytest.raises(exc) as ei:
        Simulator(cfg, seed=0)
    print(f"\n{cfg['economizer']} -> {ei.type.__name__}: {ei.value}")
    assert word in str(ei.value)


def test_dh_sub_design_too_large_raises():
    """dh_sub_design >= h_f(p0) - h_DA would put the outlet below the DA water:
    phi <= 0. Needs p0 and h_DA, so it is checked at design."""
    cfg = _cfg("two_state_1e", "enabled")
    cfg["economizer"]["dh_sub_design"] = 1.0e6
    with pytest.raises(ValueError) as ei:
        Simulator(cfg, seed=0)
    print(f"\ndh_sub_design 1.0e6 -> {ei.value}")
    assert "dh_sub_design" in str(ei.value)


# ------------------------------------------------------------ bit-identity (absent == disabled == stage 1)

def _run_canonical(fidelity: str, scenario: str, eco: str) -> Simulator:
    sc = load_scenario(data.builtin_scenarios()[scenario])
    sim = Simulator(_cfg(fidelity, eco), scenario=sc)
    sim.initialize_steady_state(sc.load_mw)
    sim.run()
    return sim


@pytest.mark.parametrize(("fidelity", "scenario"), sorted(GOLDEN))
def test_absent_and_disabled_equal_the_pinned_goldens(fidelity, scenario):
    steps, state_h, obs_h = GOLDEN[(fidelity, scenario)]
    for eco in ("absent", "disabled"):
        sim = _run_canonical(fidelity, scenario, eco)
        n = int(round(sim.t / sim.dt))
        names = sim.plant.registry.names()
        print(f"\n{fidelity} {scenario} economizer {eco}: steps {n} (golden {steps}), "
              f"{len(names)} states, last {names[-1]}, plant.economizer={sim.plant.economizer!r}\n"
              f"  state {sim.state_history_hash}\n  gold  {state_h}\n"
              f"  obs   {sim.observation_hash}\n  gold  {obs_h}")
        assert sim.plant.economizer is None
        assert "eco.h" not in names
        assert n == steps
        assert sim.state_history_hash == state_h
        assert sim.observation_hash == obs_h


# ------------------------------------------------------------ structure

@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
def test_registry_appends_eco_h_last_and_keeps_existing_slots(fidelity):
    a = _steady(fidelity, "absent", 60.0).plant.registry
    e = _steady(fidelity, "enabled", 60.0).plant.registry
    print(f"\n{fidelity}: absent {a.n} states, enabled {e.n}; last slot {e.slots[-1]}")
    assert e.n == a.n + 1
    assert e.slots[:-1] == a.slots
    assert e.slots[-1].name == "eco.h"


def test_unit_dynamics():
    """Economizer alone: m_fw = 0 -> phi q_fire / M_eff; q_fire = 0 ->
    -m_fw (h_e - h_DA)/M_eff; both zero -> exactly 0.0."""
    sim = _steady("two_state_1e", "enabled", 60.0)
    eco = sim.plant.economizer
    h_da = sim.plant.deaerator.h_fw
    y = [0.0] * sim.plant.n_states
    y[eco.i_h] = 1.2e6
    cases = [(150e6, 0.0), (0.0, 80.0), (0.0, 0.0), (150e6, 80.0)]
    for q, m in cases:
        yd = [0.0] * sim.plant.n_states
        qe = eco.derivatives(y, yd, q, m, h_da)
        exp = (eco.phi * q - m * (1.2e6 - h_da)) / eco.p.m_eff
        print(f"q_fire {q:.3e} W m_fw {m:5.1f} kg/s: Q_eco {qe:.6e} W, dh/dt {yd[eco.i_h]:+.9e} "
              f"(expected {exp:+.9e}) J/(kg s)")
        assert qe == eco.phi * q
        assert yd[eco.i_h] == exp
    yd = [0.0] * sim.plant.n_states
    eco.derivatives(y, yd, 0.0, 0.0, h_da)
    assert yd[eco.i_h] == 0.0 and math.copysign(1.0, yd[eco.i_h]) == 1.0


def test_design_numbers():
    sim = _steady("astrom_bell_3e", "enabled", 60.0)
    eco = sim.plant.economizer
    p0 = sim.cfg["design"]["p_drum"]
    print(f"\nphi {eco.phi:.6f} (DESIGN 0.280644); h_e0 {eco.h_e0:.1f} J/kg (DESIGN 1110040); "
          f"h_f(p0) {sp.h_f(p0):.1f}, dh_sub {eco.p.dh_sub_design}")
    assert eco.h_e0 == sp.h_f(p0) - eco.p.dh_sub_design
    assert eco.phi == pytest.approx(0.280644, abs=1e-6)
    assert eco.h_e0 == pytest.approx(1110040.0, abs=1.0)


# ------------------------------------------------------------ steady states

@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
def test_steady_outlet_is_design_value_and_firing_unchanged(fidelity):
    for mw in LOADS:
        off = _steady(fidelity, "absent", mw)
        on = _steady(fidelity, "enabled", mw)
        eco = on.plant.economizer
        h_e = float(on.y[eco.i_h])
        x_off = float(off.y[off.plant.firing.i_x])
        x_on = float(on.y[on.plant.firing.i_x])
        print(f"\n{fidelity} {mw:4.0f} MW: h_e {h_e:.4f} J/kg (design h_e0 {eco.h_e0:.4f}, "
              f"diff {h_e - eco.h_e0:+.3e}); firing.x without {x_off:.12f} with {x_on:.12f} "
              f"(diff {x_on - x_off:+.2e}); firing_cmd {off.commands.firing_cmd:.12f} / "
              f"{on.commands.firing_cmd:.12f}; init resid {on.steady_state_residual_norm():.2e}; "
              f"Aux q_eco {on.last_aux.q_eco / 1e6:.4f} MW h_eco {on.last_aux.h_eco:.1f}")
        assert abs(h_e - eco.h_e0) < 1.0
        assert abs(x_on - x_off) < 1e-9
        assert abs(on.commands.firing_cmd - off.commands.firing_cmd) < 1e-9
        assert on.last_aux.h_eco == h_e
        assert on.last_aux.q_eco == eco.phi * on.last_aux.q_fire


# ------------------------------------------------------------ conservation

@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
def test_mass_inventory_includes_holdup(fidelity):
    sim = _steady(fidelity, "enabled", 60.0)
    p, y, aux = sim.plant, sim.y, sim.last_aux
    yl = y.tolist()
    parts = (p.drum.mass(yl) + yl[p.condenser.i_m] + yl[p.deaerator.i_m]
             + p.turbine.chest_holdup(yl) + p.piping_holdup)
    tot = p.total_water_mass(y, aux)
    print(f"\n{fidelity}: total {tot:.6f} kg, sum without economizer {parts:.6f} kg, "
          f"difference {tot - parts:.6f} kg (m_water {p.economizer.p.m_water})")
    assert tot - parts == pytest.approx(p.economizer.p.m_water, abs=1e-6)
    # drift over the canonical load_step with the economizer present
    sc = load_scenario(data.builtin_scenarios()["load_step"])
    sim = Simulator(_cfg(fidelity, "enabled"), scenario=sc)
    sim.initialize_steady_state(sc.load_mw)
    sim.run()
    rep = sim.audit()
    print(f"{fidelity} load_step with economizer: t {sim.t:.1f} s, mass drift fraction "
          f"{rep.mass_drift_frac:+.3e} (limit 1e-9), envelope {sim.envelope_exit!r}")
    assert sim.envelope_exit is None
    assert abs(rep.mass_drift_frac) <= 1e-9


def _stored_energy(plant, y) -> float:
    """Drum-circuit fluid (+ AB metal) energy plus M_eff*h_e [J]. AB: the
    quantity whose time derivative is row 2 (rho_s h_s V_st + rho_w h_w V_wt
    - p V_t + m_t c_p t_s); two_state: U."""
    d = plant.drum
    yl = list(map(float, y))
    if hasattr(d, "i_vsd"):
        p = yl[d.i_p]
        _, rw, rs, hw, hs, *_ = d._props(p)
        vwt = yl[d.i_vwt]
        e = rw * hw * vwt + rs * hs * (d.vt - vwt) - p * d.vt + d.mt * d.cp * sp.tsat(p)
    else:
        e = yl[d.i_u]
    return e


@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
def test_energy_integral_over_a_load_ramp(fidelity):
    """[E_drum + M_eff h_e](t) - (0) = integral of (q_fire + m_fw h_DA - m_s h_s
    - m_leak h_leak) dt, the boundary of drum + economizer, integrated with the
    same RK4 weights the simulator uses (stage powers from each stage's Aux).
    Load ramp 60 -> 45 MW (non-vital block, 300 s) at 10 s, run 900 s."""
    probe = _steady(fidelity, "enabled", 60.0)
    nv0 = probe.plant.loads.nonvital.p0
    sc = Scenario(name="eco_energy", seed=0, load_mw=60.0, mode="islanded",
                  events=(ScenarioEvent(10.0, "set_load",
                                        {"target": "nonvital", "p0": nv0 - 15e6, "ramp_s": 300.0}),),
                  max_t=900.0)
    sim = Simulator(_cfg(fidelity, "enabled"), scenario=sc)
    sim.initialize_steady_state(60.0)
    plant = sim.plant
    eco = plant.economizer
    h_da = plant.deaerator.h_fw
    acc = {"bnd": 0.0, "fire": 0.0}

    def power(aux):
        m_s = aux.m_throttle + aux.m_peg + aux.m_relief
        return aux.q_fire + aux.m_fw * h_da - m_s * aux.h_g_drum - aux.m_leak * aux.h_leak

    def rk4(self):   # identical arithmetic to Simulator._rk4, plus stage powers
        f = self.plant.deriv
        y, dt, cmds, disc = self.y, self.dt, self.commands, self.disc
        k1, a1 = f(y, cmds, disc)
        k2, a2 = f(y + 0.5 * dt * k1, cmds, disc)
        k3, a3 = f(y + 0.5 * dt * k2, cmds, disc)
        k4, a4 = f(y + dt * k3, cmds, disc)
        y_new = y + (dt / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
        _, aux = f(y_new, cmds, disc)
        acc["bnd"] += dt / 6.0 * (power(a1) + 2.0 * power(a2) + 2.0 * power(a3) + power(a4))
        acc["fire"] += dt / 6.0 * (a1.q_fire + 2.0 * a2.q_fire + 2.0 * a3.q_fire + a4.q_fire)
        return y_new, aux

    sim._rk4 = types.MethodType(rk4, sim)
    e0 = _stored_energy(plant, sim.y)
    h0 = float(sim.y[eco.i_h])
    worst, worst_mut, h_lo, h_hi = 0.0, 0.0, h0, h0
    while sim.t < 900.0 - 0.5 * sim.dt:
        sim.step()
        assert sim.envelope_exit is None
        h = float(sim.y[eco.i_h])
        h_lo, h_hi = min(h_lo, h), max(h_hi, h)
        d_drum = _stored_energy(plant, sim.y) - e0
        d_eco = eco.p.m_eff * (h - h0)
        worst = max(worst, abs(d_drum + d_eco - acc["bnd"]))
        worst_mut = max(worst_mut, abs(d_drum - acc["bnd"]))
    rel, rel_mut = worst / acc["fire"], worst_mut / acc["fire"]
    print(f"\n{fidelity}: integral q_fire dt {acc['fire']:.6e} J; h_e range {h_lo:.1f}..{h_hi:.1f} J/kg; "
          f"max |dE - integral boundary| {worst:.4e} J = {rel:.3e} of integral q_fire (limit 1e-5); "
          f"mutation (M_eff h_e omitted) {worst_mut:.4e} J = {rel_mut:.3e} (must exceed 1e-4)")
    assert rel <= 1e-5
    assert rel_mut > 1e-4


# ------------------------------------------------------------ envelope

@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
def test_envelope_exit_at_saturation(fidelity):
    sim = _steady(fidelity, "enabled", 60.0)
    plant, eco = sim.plant, sim.plant.economizer
    y = sim.y.copy()
    _, aux = plant.deriv(y, sim.commands, sim.disc)
    hf = sp.h_f(aux.p_drum)
    out = {}
    for dh in (-1.0, +1.0):
        y[eco.i_h] = hf + dh
        _, aux = plant.deriv(y, sim.commands, sim.disc)
        out[dh] = plant.envelope(y, aux)
        print(f"\n{fidelity}: h_e = h_f(p) {dh:+.0f} J/kg -> envelope {out[dh]!r}")
    assert out[-1.0] is None
    assert out[+1.0] == "economizer steaming (outlet at saturation)"
    # through the simulator: a state well above saturation ends the run at the step
    sim.y[eco.i_h] = hf + 200.0
    h_state, h_obs = sim.state_history_hash, sim.observation_hash
    obs = sim.step()
    print(f"{fidelity}: step from h_e = h_f + 200 J/kg -> envelope_exit {obs.envelope_exit!r}, "
          f"t {sim.t}, hashes unchanged {sim.state_history_hash == h_state and sim.observation_hash == h_obs}")
    assert obs.envelope_exit == "economizer steaming (outlet at saturation)"
    assert sim.t == 0.0
