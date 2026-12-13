"""0.4.0 M0 — golden-hash gate.

Every 0.4.0 milestone after M2 (the deliberate physics change) must leave
these unchanged (plan invariant I1: a new feature at its default is
bit-identical to the feature not existing).

Provenance: computed 2026-11-07 by scripts/golden_hashes.py run against a
pristine worktree of 9464eb2 (hotwell 0.3.0, the last commit before any 0.4.0
edit). The script ran each scenario with the Simulator.run() stopping rule and
computed the observation hash OUTSIDE the simulator, from the Observation
objects step() returned, so the in-simulator `observation_hash` added in M0 is
checked against an implementation it doesn't share. The command and its
output are recorded in progress-20261107.md.

The two hashes have different sensitivity (mutation check, 2026-11-07): scaling
the drum-level kp by (1 + 1e-7) changed the STATE hash but not the OBSERVATION
hash, because quantization absorbs sub-LSB differences in truth. So the state
hash is the gate for "physics unchanged" and the observation hash is the gate
for "what a consumer saw is unchanged"; neither one substitutes for the other.

Observation goldens re-pinned 2026-11-07 when the encoding gained the alarm
list (Alan's amendment, before M2); the state goldens didn't change.

RE-PINNED IN M2 (2026-11-07), deliberately: backpressure- and inlet-pressure-
dependent turbine work plus the COND_P_HIHI trip is the one hash-breaking
milestone of 0.4.0. Values from `scripts/golden_hashes.py` on the M2 tree (two
identical runs). Before M2 the values were the 0.3.0 ones (9464eb2, see git
history). Every later milestone must leave these unchanged.

AB + 3E entries RE-PINNED IN M4b (2026-11-07), deliberately: three-element
level-trim retune kp 15/ki 0.15 -> kp 30/ki 0.075 (the AB slow level mode was
unstable; HANDOFF 0.4.0 M4b). The two_state + 1E entries are unchanged (that
loop doesn't use the trim), checked by diffing scripts/golden_hashes.py output.

Observation goldens RE-PINNED IN M5b (2026-11-07): OBSERVATION_SPEC grew by 4
instruments (makeup_flow, makeup_valve_pos, cp1/cp2_npsh_margin). All six STATE
goldens and step counts are unchanged: gate G1, the makeup valve stays exactly
closed in every canonical scenario.

0.4.1 (2026-11-29): the two cp1_trip_unrecovered entries RE-PINNED,
deliberately: the drum safety valve now acts on the process pressure, not on
the sensed drum_pressure (fix 2; it lifts at a slightly different step after
the trip). The other four entries are unchanged. Checked by running every
scenario with only the safety valve's channel reverted to `sensed`: all six
state and observation hashes and step counts then equal the 0.4.0 goldens, so
the protection-transmitter channel (fix 3) and the envelope guard (fix 1) are
bit-identical here. New values from scripts/golden_hashes.py.

0.5 prototype (D1, closure-economizer study, 2026-12-11): the three
astrom_bell_3e entries RE-PINNED, deliberately: row 4 of the AB drum now uses
T_d = rho_s*V_sd0/q_s (steam drawn from the drum), V_sd0 typed (rule B). The
positivity band / td_max / two envelope reasons left every entry unchanged
(scripts/golden_hashes.py output identical before and after them). The three
two_state_1e entries are unchanged. New values from scripts/golden_hashes.py.
"""
import pytest

from hotwell import data
from hotwell.plant import load_config
from hotwell.scenario import Scenario, ScenarioEvent, load_scenario
from hotwell.simulator import Simulator

FIDELITIES = {
    "two_state_1e": ("two_state", False),
    "astrom_bell_3e": ("astrom_bell", True),
}

# (fidelity, scenario) -> (steps, state_history_hash, observation_hash)
GOLDEN = {
    ("two_state_1e", "cp1_trip_unrecovered"): (
        8555,
        "201f84cdac27406367a3db5194a8db0597b3d824eb1cb07f80b72f64180451e6",
        "ce91e6f2c9993377efb23bcafeb6665d6c675a7c7d791b17a64af27a0e4860c7"),
    ("two_state_1e", "cp1_trip_recovered"): (
        18000,
        "6cbd92b7a3e8e743e28fe7c7eddf6163f75489a7480714590f1cc0b55bdaf383",
        "5007928c254cf605d624b8d285d4295062648304720f06de406673ba51fb5de8"),
    ("two_state_1e", "load_step"): (
        18000,
        "6f3a68d59576f8914912e8ef75a9ef2533c5691bcd6dac5917e61129b259a8b3",
        "bc451e55535bc0149307a18a541b5c36d47800ea4f2de82ef69e729dc95680cc"),
    ("astrom_bell_3e", "cp1_trip_unrecovered"): (
        8901,
        "67eff930c06726d3be5e315c6e50677452e31bb199e3da02d0ce0706fb30bff4",
        "58b261265cc4b75620f60d25cc50ada3bc6ba6d1e144f23286e8cddf1cdc6e2d"),
    ("astrom_bell_3e", "cp1_trip_recovered"): (
        18000,
        "0dc6c6a20c918b400f146240e54923d86a542d297ee3e21c21bcf95a8c90638a",
        "019c8863d0b81e0a7bcc94148355d8f5516439c414b35e2584f27a95ebca5f69"),
    ("astrom_bell_3e", "load_step"): (
        18000,
        "1f182dd27832a16ea51b575456e6e1671c509dcfad5baa6d110312158f5e927c",
        "f98d5ac06c6f72c7d6d69dec4902b44a6c1db0a64d5ef974aaf4293021ace0e6"),
}


def _run(fidelity: str, scenario: str) -> Simulator:
    model, three_element = FIDELITIES[fidelity]
    cfg = load_config()
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    sc = load_scenario(data.builtin_scenarios()[scenario])
    sim = Simulator(cfg, scenario=sc)
    sim.initialize_steady_state(sc.load_mw)
    sim.run()
    return sim


@pytest.mark.parametrize(("fidelity", "scenario"), sorted(GOLDEN))
def test_golden_hashes(fidelity: str, scenario: str):
    steps, state_h, obs_h = GOLDEN[(fidelity, scenario)]
    sim = _run(fidelity, scenario)
    n = int(round(sim.t / sim.dt))
    print(f"\n{fidelity:15s} {scenario:22s} steps {n} (golden {steps}) "
          f"t={sim.t:.2f} dead={sim.disc.plant_dead}\n"
          f"  state {sim.state_history_hash}\n  golden {state_h}\n"
          f"  obs   {sim.observation_hash}\n  golden {obs_h}")
    assert sim.envelope_exit is None
    assert n == steps
    assert sim.state_history_hash == state_h
    assert sim.observation_hash == obs_h


def test_observation_hash_is_deterministic_and_distinct_from_state_hash():
    """Two identical runs agree on both hashes; the two hashes aren't the same
    digest (they cover different byte streams)."""
    a = _run("two_state_1e", "cp1_trip_unrecovered")
    b = _run("two_state_1e", "cp1_trip_unrecovered")
    print(f"\nrun A obs {a.observation_hash}\nrun B obs {b.observation_hash}")
    assert a.observation_hash == b.observation_hash
    assert a.state_history_hash == b.state_history_hash
    assert a.observation_hash != a.state_history_hash


def test_observation_hash_before_any_step_is_empty_digest():
    """initialize_steady_state's observation isn't hashed (same rule as the
    state hash: post-step only)."""
    sim = Simulator(load_config(), seed=0)
    sim.initialize_steady_state(60.0)
    empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert sim.observation_hash == empty
    assert sim.state_history_hash == empty


def test_alarm_ack_reaches_observation_hash_but_not_state_hash():
    """Acknowledging an alarm changes what the operator sees (active ->
    acknowledged) but not the physics. A +0.2 m drum-level bias at t = 1 s
    lights DRUM_LVL_HI (sensed > 0.15 m for 2 s); run B acknowledges it."""
    sc = Scenario(name="ack_probe", seed=0, load_mw=60.0, mode="islanded",
                  events=(ScenarioEvent(1.0, "sensor_fault",
                                        {"target": "drum_level", "kind": "bias",
                                         "bias": 0.2}),),
                  max_t=30.0)
    runs = []
    for ack in (False, True):
        sim = Simulator(load_config(), scenario=sc)
        sim.initialize_steady_state(sc.load_mw)
        acked = False
        while sim.t < 6.0:
            act = None
            if ack and not acked and ("DRUM_LVL_HI", "active") in sim.last_obs.alarms:
                act, acked = {"alarm.ack": "DRUM_LVL_HI"}, True
            sim.step(act)
        print(f"\nack={ack}: alarms {sim.last_obs.alarms} rejected {sim.rejected}"
              f"\n  state {sim.state_history_hash}\n  obs   {sim.observation_hash}")
        runs.append(sim)
    a, b = runs
    assert ("DRUM_LVL_HI", "active") in a.last_obs.alarms
    assert ("DRUM_LVL_HI", "acknowledged") in b.last_obs.alarms
    assert not b.rejected
    assert a.state_history_hash == b.state_history_hash
    assert a.observation_hash != b.observation_hash
