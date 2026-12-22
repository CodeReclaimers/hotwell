"""Local indicators (gauge glasses read on rounds), hotwell.local (2026-12-22).

Every test prints what it measured.
"""
import numpy as np
import pytest
from test_golden_hashes import FIDELITIES

from hotwell.local import LOCAL_SPEC
from hotwell.plant import load_config
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import Simulator

NAMES = [s.name for s in LOCAL_SPEC]
TRUTH = {s.name: s.truth for s in LOCAL_SPEC}


def _sim(events=(), seed=0, max_t=7200.0, fidelity=None, **cfg_over) -> Simulator:
    cfg = load_config()
    if fidelity is not None:
        model, te = FIDELITIES[fidelity]
        cfg["drum"]["model"] = model
        cfg["control"]["drum_level"]["three_element"] = te
    for k, v in cfg_over.items():
        sec, key = k.split("__")
        cfg[sec][key] = v
    sc = Scenario("local", seed, 60.0, "islanded", tuple(events), max_t)
    sim = Simulator(cfg, scenario=sc)
    sim.initialize_steady_state(60.0)
    return sim


def _advance(sim, t_end):
    while sim.t < t_end - 0.5 * sim.dt:
        sim.step()


@pytest.mark.parametrize("name", NAMES)
def test_reading_statistics_at_steady_state(name):
    """2000 readings of a steady truth: on the 1/2-inch grid, unbiased, and spread
    sqrt(sigma^2 + res^2/12) (reading error plus rounding)."""
    sim = _sim()
    res, sig = sim.local.resolution[name], sim.local.sigma[name]
    truth = getattr(sim.last_aux, TRUTH[name])
    v = np.array([sim.read_local(name).value for _ in range(2000)])
    k = v / res
    want_sd = np.sqrt(sig ** 2 + res ** 2 / 12.0)
    print(f"\n{name}: truth {truth * 1e3:+.3f} mm; mean {v.mean() * 1e3:+.3f} mm, "
          f"sd {v.std() * 1e3:.3f} mm (expected {want_sd * 1e3:.3f}); "
          f"95 % of |reading - truth| <= {np.quantile(np.abs(v - truth), 0.95) / 0.0254:.3f} in")
    assert np.allclose(k, np.round(k), atol=1e-9)
    assert abs(v.mean() - truth) < 4 * want_sd / np.sqrt(len(v))
    assert v.std() == pytest.approx(want_sd, rel=0.08)


def test_reading_changes_nothing_but_its_own_stream():
    """Same seed, with and without hourly readings: identical state history and
    identical observations at every step."""
    a, b = _sim(), _sim()
    obs_a, obs_b = [], []
    while a.t < 3600.0 - 0.5 * a.dt:
        obs_a.append(a.step().values)
        obs_b.append(b.step().values)
        if abs(b.t % 600.0) < 0.5 * b.dt:
            for n in NAMES:
                b.read_local(n)
    print(f"\nstate hash with reads {b.state_history_hash[:16]}, "
          f"without {a.state_history_hash[:16]}")
    assert a.state_history_hash == b.state_history_hash
    assert obs_a == obs_b


def test_one_draw_per_reading_even_off_scale():
    """An off-scale reading still consumes exactly one draw, so later readings in
    a run and its twin stay paired."""
    sim = _sim()
    lo = LOCAL_SPEC[0].lo
    class Low:   # a fake Aux with the drum level below the glass
        drum_level_collapsed = lo - 1.0
    r = sim.local.read("drum_glass", Low(), 0.0)
    after_off = sim.read_local("drum_glass").value
    ref = _sim()
    ref.read_local("drum_glass")
    after_on = ref.read_local("drum_glass").value
    print(f"\noff-scale reading {r}; next reading {after_off} vs {after_on} after an on-scale one")
    assert r.value is None and r.off_scale == "low"
    assert after_off == after_on


def test_off_scale_high_and_bad_config():
    sim = _sim()
    class High:
        hw_level_rel = 99.0
    assert sim.local.read("hotwell_glass", High(), 0.0).off_scale == "high"
    with pytest.raises(KeyError):
        sim.read_local("drum_gauge")
    cfg = load_config()
    cfg["local_indicators"]["drum_glass"]["resolution"] = 0.0
    with pytest.raises(ValueError, match="resolution"):
        Simulator(cfg, seed=0)
    cfg = load_config()
    cfg["local_indicators"]["feed_glass"] = {}
    with pytest.raises(ValueError, match="unknown"):
        Simulator(cfg, seed=0)


def test_drum_glass_reads_collapsed_whatever_the_transmitter_reads():
    sim = _sim(fidelity="astrom_bell_3e", sensors__drum_level_reads="froth")
    sim.load_driver.set_load("nonvital", sim.plant.loads.nonvital.p0 - 24.0e6, 0.0)
    _advance(sim, 60.0)
    a = sim.last_aux
    v = np.array([sim.read_local("drum_glass").value for _ in range(400)])
    print(f"\nfroth {a.drum_level_froth * 1e3:+.1f} mm, collapsed "
          f"{a.drum_level_collapsed * 1e3:+.1f} mm, glass mean {v.mean() * 1e3:+.1f} mm")
    assert abs(a.drum_level_froth - a.drum_level_collapsed) > 0.02
    assert abs(v.mean() - a.drum_level_collapsed) < 0.002


def _pair(events, fidelity, t_end=3600.0, every=600.0):
    """Faulted and fault-free runs with the same seed, reading every glass every
    `every` s: (readings faulted, readings twin, transmitter faulted, transmitter twin)."""
    runs = []
    for ev in (events, ()):
        sim = _sim(ev, max_t=t_end, fidelity=fidelity)
        rd, tx = {n: [] for n in NAMES}, []
        while sim.t < t_end - 0.5 * sim.dt:
            obs = sim.step()
            if abs(sim.t % every) < 0.5 * sim.dt:
                for n in NAMES:
                    rd[n].append(sim.read_local(n).value)
                tx.append(obs.values["drum_level"])
        runs.append((rd, tx))
    return runs[0][0], runs[1][0], runs[0][1], runs[1][1]


@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
def test_twin_shares_reading_errors_under_an_instrument_fault(fidelity):
    """A drum_level transmitter drift: the loop holds the biased reading on setpoint,
    so the transmitter barely differs from the twin's while the TRUE level moves by
    the bias, and the drum glass shows it. Both runs share every reading error, so
    the glass difference is the true-level difference, rounded."""
    drift = ScenarioEvent(300.0, "sensor_fault", {"target": "drum_level", "kind": "drift",
                                                  "rate": -2.0e-5, "max_bias": 0.06})
    gf, gt, xf, xt = _pair((drift,), fidelity)
    d_glass = np.array(gf["drum_glass"]) - np.array(gt["drum_glass"])
    d_tx = np.array(xf) - np.array(xt)
    print(f"\n{fidelity}: drum glass faulted - twin [mm]: {np.round(d_glass * 1e3, 1).tolist()}"
          f"\ndrum transmitter faulted - twin [mm]: {np.round(d_tx * 1e3, 1).tolist()}")
    # the loop keeps the transmitter on setpoint, so the transmitter difference stays
    # small while the glass (true level) rises by the bias: 0.06 m at the end
    assert abs(d_tx[-1]) < 0.0127
    assert d_glass[-1] > 0.04


@pytest.mark.parametrize("fidelity", sorted(FIDELITIES))
def test_tube_leak_glass_agrees_with_the_transmitter(fidelity):
    """A tube leak is a real loss of water: the drum transmitter is healthy, so the
    drum glass and the transmitter agree (within the glass's reading error)."""
    leak = ScenarioEvent(300.0, "tube_leak", {"m_dot_design": 1.0})
    gf, gt, xf, xt = _pair((leak,), fidelity)
    d = np.array(gf["drum_glass"]) - np.array(xf)
    print(f"\n{fidelity} leak: drum glass - transmitter [mm]: {np.round(d * 1e3, 1).tolist()}")
    assert np.max(np.abs(d)) < 0.03          # 3 sigma of reading error plus rounding
