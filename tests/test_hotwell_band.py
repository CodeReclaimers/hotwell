"""The hotwell runs mid-band and rides the load swing without makeup.

With the D1 drum closure the drum circuit holds about 2.2 t more water at
36 MW than at 60 MW; the hotwell supplies it and takes it back. The plant
starts at condenser.hw_level_init above the nominal mark and the makeup valve
opens only below the bottom of that swing.

Every test prints what it measured.
"""
import numpy as np
import pytest

from hotwell.plant import load_config
from hotwell.simulator import Simulator

from test_golden_hashes import FIDELITIES


def _cfg(fidelity: str, eco: bool) -> dict:
    cfg = load_config()
    model, three_element = FIDELITIES[fidelity]
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    cfg["economizer"]["enabled"] = eco
    return cfg


def cfg_mu_sp(sim) -> float:
    return sim.cfg["control"]["hotwell_level"]["setpoint"]


def cfg_spill_sp(sim) -> float:
    return sim.cfg["control"]["hotwell_spill"]["setpoint"]


def test_hotwell_is_sized_for_the_load_swing():
    """16 m2 (was 8): the drum circuit moves about 5.9 t between 36 and 66 MW
    (Astrom-Bell), which is 0.37 m of level here. The valves' setpoints sit
    0.3 m either side of the nominal mark, 0.2 m inside the alarms, and the
    loop gains are doubled with the area so the loop gain kp/(rho*A) is as it was."""
    cfg = load_config()
    c, mu, spl = cfg["condenser"], cfg["control"]["hotwell_level"], cfg["control"]["hotwell_spill"]
    rho = 992.0
    band_kg = rho * c["a_hotwell"] * 0.5
    t_band = band_kg / c["m_exh_rated"]
    print(f"hotwell area {c['a_hotwell']} m2; start {c['hw_level_init']:+.2f} m; 0.5 m of level = "
          f"{band_kg / 1e3:.2f} t = {t_band:.0f} s of rated condensate (rule >= 45 s); "
          f"makeup sp {mu['setpoint']:+.2f} kp {mu['kp']} ki {mu['ki']}; "
          f"spill sp {spl['setpoint']:+.2f} kp {spl['kp']} ki {spl['ki']}; "
          f"kp/A {mu['kp'] / c['a_hotwell']:.4f} (was 13/8 = {13 / 8:.4f})")
    assert c["a_hotwell"] == 16.0
    assert c["hw_level_init"] == 0.07
    assert t_band >= 45.0
    assert mu["setpoint"] == -0.30 and spl["setpoint"] == 0.30
    assert mu["kp"] / c["a_hotwell"] == 13.0 / 8.0 and mu["ki"] / c["a_hotwell"] == 0.044 / 8.0
    assert spl["kp"] == -mu["kp"] and spl["ki"] == -mu["ki"]


@pytest.mark.slow
@pytest.mark.parametrize("eco", [False, True])
def test_ab_cycle_from_60_mw_stays_between_the_valve_setpoints(eco):
    """60 -> 36 -> 66 -> 36 -> 60 MW: the 60 MW start gives the highest level
    (the plant starts at the same level whatever the load)."""
    sim = Simulator(_cfg("astrom_bell_3e", eco), seed=0)
    sim.initialize_steady_state(60.0)
    nv0 = sim.plant.loads.nonvital.p0
    plan = [(300.0 + 2700.0 * k, nv0 + (mw - 60.0) * 1e6) for k, mw in enumerate((36.0, 66.0, 36.0, 60.0))]
    lo = hi = sim.last_aux.hw_level_rel
    mu_max = sx_max = 0.0
    while sim.t < 11100.0 - 0.5 * sim.dt:
        if plan and sim.t >= plan[0][0] - 1e-9:
            sim.load_driver.set_load("nonvital", plan.pop(0)[1], 300.0)
        sim.step()
        lo, hi = min(lo, sim.last_aux.hw_level_rel), max(hi, sim.last_aux.hw_level_rel)
        mu_max, sx_max = max(mu_max, sim.commands.mu_x), max(sx_max, sim.commands.spill_x)
    print(f"astrom_bell_3e eco={eco} from 60 MW: hotwell {lo * 1e3:+.0f}..{hi * 1e3:+.0f} mm "
          f"(valves at {cfg_mu_sp(sim) * 1e3:+.0f} / {cfg_spill_sp(sim) * 1e3:+.0f} mm); "
          f"max makeup cmd {mu_max}, max spill cmd {sx_max}; dead {sim.disc.plant_dead}")
    assert not sim.disc.plant_dead
    assert mu_max == 0.0 and sx_max == 0.0
    assert cfg_mu_sp(sim) + 0.05 < lo and hi < cfg_spill_sp(sim) - 0.05


@pytest.mark.parametrize("load_mw", [36.0, 60.0, 66.0])
def test_plant_starts_at_the_configured_hotwell_level(load_mw):
    cfg = load_config()
    sim = Simulator(cfg, seed=0)
    sim.initialize_steady_state(load_mw)
    h0 = cfg["condenser"]["hw_level_init"]
    sp = cfg["control"]["hotwell_level"]["setpoint"]
    print(f"{load_mw} MW: hotwell level {sim.last_aux.hw_level_rel:+.6f} m (configured {h0:+.3f}); "
          f"makeup opens at {sp:+.2f} m; residual {sim.steady_state_residual_norm():.2e}")
    assert sim.last_aux.hw_level_rel == pytest.approx(h0, abs=1e-9)
    assert sim.commands.mu_x == 0.0


@pytest.mark.slow
@pytest.mark.parametrize("fidelity,eco", [(f, e) for f in sorted(FIDELITIES) for e in (False, True)])
def test_load_cycle_stays_inside_the_band_without_makeup(fidelity, eco):
    """66 -> 36 -> 66 MW with 5-minute ramps and 40-minute holds, fault-free."""
    sim = Simulator(_cfg(fidelity, eco), seed=0)
    sim.initialize_steady_state(66.0)
    nv0 = sim.plant.loads.nonvital.p0
    plan = [(300.0, nv0 - 30.0e6), (3000.0, nv0)]
    lo = hi = sim.last_aux.hw_level_rel
    makeup_max = 0.0
    hw_alarms = set()
    while sim.t < 5700.0 - 0.5 * sim.dt:
        if plan and sim.t >= plan[0][0] - 1e-9:
            sim.load_driver.set_load("nonvital", plan.pop(0)[1], 300.0)
        obs = sim.step()
        lo, hi = min(lo, sim.last_aux.hw_level_rel), max(hi, sim.last_aux.hw_level_rel)
        makeup_max = max(makeup_max, sim.commands.mu_x)
        hw_alarms |= {a for a, _ in obs.alarms if a.startswith("HOTWELL")}
    print(f"{fidelity} eco={eco}: hotwell {lo * 1e3:+.0f}..{hi * 1e3:+.0f} mm; "
          f"max makeup command {makeup_max}; hotwell alarms {sorted(hw_alarms)}; dead {sim.disc.plant_dead}")
    assert not sim.disc.plant_dead
    assert makeup_max == 0.0
    assert hw_alarms == set()
    assert cfg_mu_sp(sim) < lo and hi < cfg_spill_sp(sim)
