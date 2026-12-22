"""A dead bus puts the fire out.

The plant is islanded: a turbine trip opens the generator breaker and the bus
goes dead. The fuel pump and the furnace fans are motors on that bus, so the
furnace trips with the four pumps (master fuel trip, first-out label
MFT:bus_dead). Until 2026-12-20 the boiler kept firing with no power and no
feed until the drum boiled down to the low-low level trip.

Every test prints what it measured.
"""
import pytest

from hotwell.plant import load_config
from hotwell.simulator import Simulator

from test_golden_hashes import FIDELITIES


def _sim(fidelity: str, mw: float) -> Simulator:
    cfg = load_config()
    model, three_element = FIDELITIES[fidelity]
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    sim = Simulator(cfg, seed=7)
    sim.initialize_steady_state(mw)
    return sim


@pytest.mark.parametrize("fidelity", list(FIDELITIES))
@pytest.mark.parametrize("mw", [36.0, 66.0])
def test_turbine_trip_trips_the_furnace(fidelity, mw):
    sim = _sim(fidelity, mw)
    for _ in range(200):
        sim.step()
    q0 = sim.last_aux.q_fire
    obs = sim.step({"trips.manual_turbine": True})
    fo = [c for _, c in sim.engine.first_out]
    x_fire = float(sim.y[sim.plant.firing.i_x])
    # a normal run ends here (plant dead); follow the model for up to 60 s more
    # to see where the plant goes. The Astrom-Bell drum can leave its envelope:
    # with the fire out the steam in the risers collapses and drum water fills
    # them (measured, not asserted).
    p_max, l_min, lifted, q_max = 0.0, 9.0, False, 0.0
    t_trip = sim.t
    for _ in range(int(60.0 / sim.dt)):
        if sim.step().envelope_exit is not None:
            break
        a = sim.last_aux
        p_max, l_min = max(p_max, a.p_drum), min(l_min, a.drum_level_froth)
        q_max = max(q_max, a.q_fire)
        lifted = lifted or sim.disc.safety_open
    print(f"\n{fidelity} {mw:.0f} MW: firing before {q0 / 1e6:.1f} MW; at the trip step mft "
          f"{sim.disc.mft}, firing actuator {x_fire}, plant_dead {obs.plant_dead}, first_out {fo}; "
          f"next 60 s: firing max {q_max / 1e6:.3f} MW, drum pressure max {p_max / 1e6:.3f} MPa, "
          f"lowest level {l_min:+.3f} m, safety valve lifted {lifted}, followed {sim.t - t_trip:.2f} s, "
          f"envelope {sim.envelope_exit}")
    assert fo[0] == "MANUAL_TURBINE_TRIP"
    assert "MFT:bus_dead" in fo
    assert sim.disc.mft and x_fire == 0.0
    assert obs.plant_dead            # fuel tripped and all pumps stopped
    assert q_max == 0.0
    assert not lifted and p_max < 8.4e6   # no fire: no pressure excursion


def test_fuel_trip_alone_leaves_the_bus_alive():
    """The other direction is unchanged: a master fuel trip does not open the
    breaker; the turbine runs on stored steam until its own trips act."""
    sim = _sim("two_state_1e", 60.0)
    sim.step()
    sim.step({"trips.manual_mft": True})
    fo = [c for _, c in sim.engine.first_out]
    print(f"\nmanual MFT: breaker closed {sim.disc.breaker_closed}, turbine trip "
          f"{sim.disc.turbine_trip}, first_out {fo}")
    assert sim.disc.mft and sim.disc.breaker_closed and not sim.disc.turbine_trip
    assert "MFT:bus_dead" not in fo


def test_reset_after_a_turbine_trip_clears_the_fuel_trip():
    """trips.reset clears the bus-dead fuel trip together with the turbine
    trip (neither holds a protection latch after a manual trip)."""
    sim = _sim("two_state_1e", 60.0)
    sim.step()
    sim.step({"trips.manual_turbine": True})
    assert sim.disc.mft and not sim.disc.breaker_closed
    sim.apply_actions({"trips.reset": True})
    print(f"\nafter reset: mft {sim.disc.mft}, turbine trip {sim.disc.turbine_trip}, "
          f"breaker closed {sim.disc.breaker_closed}, rejected {[r.reason for r in sim.rejected]}")
    assert not sim.disc.mft and not sim.disc.turbine_trip and sim.disc.breaker_closed
