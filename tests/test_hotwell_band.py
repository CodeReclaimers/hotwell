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
    assert -0.45 < lo and hi < 0.45
