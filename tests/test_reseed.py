"""Branch a run into different random futures: Simulator.reseed_future (0.6)."""
import copy

import numpy as np
import pytest

from hotwell.plant import load_config
from hotwell.procedures import ProcedureRunner, load_procedures
from hotwell.recorder import ActionRecorder
from hotwell.rng import RESEED_TAG, STREAM_IDS, StreamBank
from hotwell.scenario import Scenario
from hotwell.simulator import Simulator

PINNED = [3569452514403673221, 1850028071021264013, 6016985109966764997]
T_Q = 30.0     # in the middle of a sensor noise block (4096 steps = 204.8 s)


def make(seed=42):
    """Everything that draws: all optional equipment, sensor, load and cloud noise."""
    cfg = load_config()
    for part in ("solar", "battery", "reboiler"):
        cfg[part]["enabled"] = True
    cfg["solar"]["random_clouds"]["depth"] = 0.5
    cfg["sensors"]["noise"] = {"mw_out": {"sigma": 2e5, "tau": 1.0},
                               "drum_level": {"sigma": 3e-3, "tau": 1.0}}
    cfg["loads"]["noise"] = {"nonvital": {"sigma_w": 2e5, "tau": 60.0},
                             "vital": {"sigma_w": 5e4, "tau": 60.0}}
    sim = Simulator(cfg, scenario=Scenario("reseed", seed, 50.0, "islanded", (), 1e6,
                                           start_hour=11.0))
    sim.initialize_steady_state(50.0)
    return sim


def snap(obj, sim):
    """Deep copy; hashlib objects cannot be deep-copied, so hand copies over."""
    return copy.deepcopy(obj, {id(h): h.copy() for h in (sim._hash, sim._obs_hash)})


def steps(sim, n):
    for _ in range(n):
        sim.step()
    return sim


@pytest.fixture(scope="module")
def at_tq():
    return steps(make(), round(T_Q / 0.05))


def test_the_tag_cannot_collide_with_an_original_stream():
    """SeedSequence pads short input with zeros, so tag 0 with salt 0 would be the
    original stream."""
    assert RESEED_TAG not in STREAM_IDS.values()
    assert RESEED_TAG != 0
    a, b = StreamBank(42), StreamBank(42)
    b.reseed(0)
    for n in STREAM_IDS:
        x, y = (k.stream(n).bit_generator.random_raw(4) for k in (a, b))
        assert not np.any(x == y), n


def test_pinned_draws_after_a_reseed():
    bank = StreamBank(42)
    bank.reseed(1)
    raw = [int(x) for x in bank.stream("sensor.drum_level").bit_generator.random_raw(3)]
    want = np.random.PCG64(np.random.SeedSequence([42, 1001, 7001, 1])).random_raw(3)
    print(f"\nnumpy {np.__version__}: raw {raw}")
    assert raw == [int(x) for x in want]
    assert raw == PINNED


def test_existing_and_new_streams_continue_alike():
    """A stream used before the reseed, however much, and one first used after it
    both start the new sequence; the generator object stays the same."""
    for n in STREAM_IDS:
        used, fresh = StreamBank(7), StreamBank(7)
        g = used.stream(n)
        g.normal(size=123)
        g.integers(10, size=3, dtype=np.uint32)     # leaves half a word buffered
        used.reseed(5)
        fresh.reseed(5)
        assert used.stream(n) is g
        assert np.array_equal(g.integers(2**32, size=5, dtype=np.uint32),
                              fresh.stream(n).integers(2**32, size=5, dtype=np.uint32)), n


@pytest.mark.parametrize("salt", [-1, 1.5, "1", None, True])
def test_bad_salts_are_refused(salt, at_tq):
    sim = snap(at_tq, at_tq)
    with pytest.raises((ValueError, TypeError), match="salt"):
        sim.reseed_future(salt)
    assert sim.streams.salt is None


def test_every_stream_differs_at_the_first_step(at_tq):
    """On the values used, not on generator state: sensor noise is drawn ahead in
    blocks, and reseeding the generators alone leaves the rest of a block in use."""
    a, b = snap(at_tq, at_tq), snap(at_tq, at_tq)
    assert 0 < a.sensors._j < a.sensors.BLOCK, "t_q must fall inside a block"
    b.reseed_future(1)
    a.step()
    b.step()
    same = [n for n, x, y in zip(a.sensors.names, a.sensors.last_draws,
                                 b.sensors.last_draws, strict=True) if x == y]
    print(f"\n{len(a.sensors.names)} instruments, unchanged at step 1: {same}")
    assert not same
    for k in a.load_driver.last_draws:
        assert a.load_driver.last_draws[k] != b.load_driver.last_draws[k]
    assert a.solar._u != b.solar._u
    for name in ("drum_glass", "hotwell_glass", "da_glass"):
        x, y = (s.streams.stream(f"local.{name}").standard_normal() for s in (a, b))
        assert x != y
    assert (a.streams.stream("operator").normal() != b.streams.stream("operator").normal())


def test_noise_state_is_kept_so_readings_do_not_jump(at_tq):
    sim = snap(at_tq, at_tq)
    u0, y0 = sim.sensors._u.copy(), sim.y.copy()
    h0 = sim.state_history_hash
    sim.reseed_future(3)
    assert np.array_equal(sim.y, y0) and sim.state_history_hash == h0
    sim.step()
    s = sim.sensors
    assert np.array_equal(s._u, s._a * u0 + s._b * s.last_draws)


def test_same_salt_same_future_other_salt_other_future(at_tq):
    out = {}
    for label, salts in {"1": (1,), "1 again": (1,), "2": (2,), "2 then 1": (2, 1),
                         "none": ()}.items():
        sim = snap(at_tq, at_tq)
        for s in salts:
            sim.reseed_future(s)
        steps(sim, 100)
        out[label] = (sim.state_history_hash, sim.observation_hash)
    print("\n" + "\n".join(f"{k:9s} {v[0][:12]} {v[1][:12]}" for k, v in out.items()))
    assert out["1"] == out["1 again"] == out["2 then 1"]
    for i in (0, 1):
        assert len({out[k][i] for k in ("1", "2", "none")}) == 3


def test_reseeding_a_copy_leaves_the_original_alone():
    a, b = steps(make(), 200), steps(make(), 200)
    c = snap(b, b)
    c.reseed_future(9)
    steps(c, 50)
    steps(a, 200)
    steps(b, 200)
    assert (a.state_history_hash, a.observation_hash) == (b.state_history_hash, b.observation_hash)


def test_a_runner_copied_with_the_simulator_follows_the_reseed(at_tq):
    runner = ProcedureRunner(load_procedures(options=at_tq.options), streams=at_tq.streams)
    sim, run = snap((at_tq, runner), at_tq)
    assert run.streams is sim.streams and sim.streams is not at_tq.streams
    sim.reseed_future(4)
    want = StreamBank(42)
    want.reseed(4)
    assert run.streams.stream("operator").normal() == want.stream("operator").normal()


def test_the_recorder_refuses_a_reseeded_run(at_tq):
    """A recording replays from the scenario's seed, so it could not reproduce one."""
    sim = snap(at_tq, at_tq)
    rec = ActionRecorder(sim)
    rec.step()
    sim.reseed_future(1)
    t = sim.t
    with pytest.raises(ValueError, match="reseed"):
        rec.step()
    assert sim.t == t
    with pytest.raises(ValueError, match="reseed"):
        rec.to_scenario()
    with pytest.raises(ValueError, match="reseed"):
        ActionRecorder(sim)
