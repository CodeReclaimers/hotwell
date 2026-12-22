"""Drum-level transmitters read the collapsed level (Alan, 2026-12-22).

`sensors.drum_level_reads`: collapsed (default) or froth. Every test prints what it
measured.
"""
import pytest
from test_golden_hashes import FIDELITIES

from hotwell.plant import load_config
from hotwell.simulator import Simulator


def _sim(reads: str | None, fidelity: str = "astrom_bell_3e", eco: bool = False) -> Simulator:
    cfg = load_config()
    model, te = FIDELITIES[fidelity]
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = te
    cfg["economizer"]["enabled"] = eco
    if reads is not None:
        cfg["sensors"]["drum_level_reads"] = reads
    return Simulator(cfg, seed=0)


def test_default_is_collapsed_and_bad_values_are_refused():
    assert load_config()["sensors"]["drum_level_reads"] == "collapsed"
    with pytest.raises(ValueError, match="drum_level_reads"):
        _sim("dp")


def test_config_without_the_key_reads_froth():
    """Documented fallback (README, manual 02, baseline.yaml): a config written
    before the key existed keeps the froth reading."""
    cfg = load_config()
    del cfg["sensors"]["drum_level_reads"]
    reads = Simulator(cfg, seed=0).plant.drum_level_reads
    print(f"\nkey missing: transmitters read {reads}")
    assert reads == "froth"


@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
@pytest.mark.parametrize("eco", [False, True])
@pytest.mark.parametrize("load_mw", [36.0, 60.0, 66.0])
def test_froth_and_collapsed_agree_in_steady_state(fidelity, eco, load_mw):
    """The transmitter is calibrated at the design point, and the steam volume below
    the surface is the same at every steady load, so the two levels agree."""
    sim = _sim(None, fidelity, eco)
    sim.initialize_steady_state(load_mw)
    a = sim.last_aux
    print(f"\n{fidelity} eco={eco} {load_mw} MW: froth {a.drum_level_froth * 1e3:+.6f} mm, "
          f"collapsed {a.drum_level_collapsed * 1e3:+.6f} mm, "
          f"sensed {sim.last_obs.values['drum_level'] * 1e3:+.1f} mm")
    assert abs(a.drum_level_froth) < 1e-6 and abs(a.drum_level_collapsed) < 1e-6


@pytest.mark.parametrize("reads", ["collapsed", "froth"])
def test_transmitter_reads_the_configured_level(reads):
    """On a -24 MW step the two levels part; the sensed value follows the setting."""
    sim = _sim(reads)
    sim.initialize_steady_state(60.0)
    sim.load_driver.set_load("nonvital", sim.plant.loads.nonvital.p0 - 24.0e6, 0.0)
    for _ in range(int(60.0 / sim.dt)):
        sim.step()
    a, s = sim.last_aux, sim.last_obs.values["drum_level"]
    want = a.drum_level_collapsed if reads == "collapsed" else a.drum_level_froth
    print(f"\n{reads}: froth {a.drum_level_froth * 1e3:+.1f} mm, collapsed "
          f"{a.drum_level_collapsed * 1e3:+.1f} mm, sensed {s * 1e3:+.1f} mm")
    assert abs(a.drum_level_froth - a.drum_level_collapsed) > 0.02   # 20 resolution steps
    assert s == pytest.approx(want, abs=1e-3)       # 1 mm resolution, no noise


def test_loss_of_feed_trips_low_low_sooner_on_the_collapsed_level():
    """Feed valve shut at 60 MW: the water falls while the froth is held up by the
    bubbles below it, so a collapsed-level trip transmitter fires earlier."""
    out = {}
    for reads in ("collapsed", "froth"):
        sim = _sim(reads)
        sim.initialize_steady_state(60.0)
        sim.step({"loop.drum_level.mode": "manual", "fw_valve.manual_cmd": 0.0})
        while sim.t < 300.0 and not sim.disc.plant_dead:
            sim.step()
        fo = [(round(t, 2), c) for t, c in sim.engine.first_out]
        a = sim.last_aux
        print(f"\n{reads}: {fo[:2]}; at the trip froth {a.drum_level_froth * 1e3:+.1f} mm, "
              f"collapsed {a.drum_level_collapsed * 1e3:+.1f} mm")
        assert fo[0][1] == "DRUM_LVL_LOLO"
        out[reads] = fo[0][0]
    assert out["collapsed"] < out["froth"] - 10.0
