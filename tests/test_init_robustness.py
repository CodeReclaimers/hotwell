"""Steady-state initialisation must succeed at every load in the operating range.

Before the joint station-service solve, `initialize_steady_state` ran up to six
warm-started hybr passes around a fixed-point update of the load blocks; a later
pass could step into a flat region of the residual (singular Jacobian) and stall,
and whether it did depended on round-off. Failures therefore moved from load to
load with any change to the plant (3 of 37 loads on a 1 MW grid for the
Astrom-Bell plant, 5 of 37 with the economizer).

Every test prints what it measured.
"""
import numpy as np
import pytest

from hotwell.plant import load_config
from hotwell.simulator import Simulator

from test_golden_hashes import FIDELITIES

CASES = [(f, e) for f in FIDELITIES for e in (False, True)]


def _cfg(fidelity: str, eco: bool) -> dict:
    cfg = load_config()
    model, three_element = FIDELITIES[fidelity]
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    cfg["economizer"]["enabled"] = eco
    return cfg


def _sweep(fidelity: str, eco: bool, loads) -> tuple[list[float], float, float]:
    failed, worst_resid, worst_block = [], 0.0, 0.0
    for mw in loads:
        sim = Simulator(_cfg(fidelity, eco), seed=0)
        try:
            sim.initialize_steady_state(float(mw))
        except RuntimeError as exc:
            failed.append(float(mw))
            print(f"  {mw:6.2f} MW FAILED: {str(exc).splitlines()[0][:80]}")
            continue
        aux = sim.last_aux
        p_blocks = sim.plant.loads.vital.p0 + sim.plant.loads.nonvital.p0
        worst_resid = max(worst_resid, sim.steady_state_residual_norm())
        worst_block = max(worst_block, abs(p_blocks + aux.p_station_service - mw * 1e6))
    return failed, worst_resid, worst_block


@pytest.mark.parametrize("fidelity,eco", CASES)
def test_init_succeeds_across_range_coarse(fidelity, eco):
    loads = np.arange(30.0, 66.01, 2.0)
    failed, resid, block = _sweep(fidelity, eco, loads)
    print(f"{fidelity} eco={eco}: {len(loads)} loads 30..66 MW step 2, failed {failed}; "
          f"worst scaled |ydot| {resid:.2e}; worst |blocks + station service - load| {block:.3e} W")
    assert failed == []
    assert resid < 1e-7
    # joint solve: the blocks absorb exactly the load minus station service
    assert block < 1.0


@pytest.mark.slow
@pytest.mark.parametrize("fidelity,eco", CASES)
def test_init_succeeds_across_range_fine(fidelity, eco):
    loads = np.arange(30.0, 66.01, 0.25)
    failed, resid, block = _sweep(fidelity, eco, loads)
    print(f"{fidelity} eco={eco}: {len(loads)} loads 30..66 MW step 0.25, failed {failed}; "
          f"worst scaled |ydot| {resid:.2e}; worst block mismatch {block:.3e} W")
    assert failed == []
    assert resid < 1e-7
    assert block < 1.0
