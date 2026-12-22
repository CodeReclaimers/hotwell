"""0.4.1: protection channels (dedicated drum-level trip transmitter, safety valve
on process pressure) and the model-envelope guard."""
import numpy as np
import pytest

from hotwell import data
from hotwell.plant import load_config
from hotwell.sensors import SensorFault
from hotwell.simulator import Simulator


def _sim(model="astrom_bell", three_element=True, load_mw=60.0, protection_path=None,
         noise=None):
    cfg = load_config()
    if noise is not None:
        cfg.setdefault("sensors", {})["noise"] = noise
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    sim = Simulator(cfg, seed=7, protection_path=protection_path)
    sim.initialize_steady_state(load_mw)
    return sim


def _steps(sim, seconds, stop=None):
    for _ in range(int(round(seconds / sim.dt))):
        sim.step()
        if stop is not None and stop(sim):
            break


# ------------------------------------------------- protection transmitter (fix 3)

def test_protection_transmitter_is_the_sensed_value_without_a_fault():
    """No instrument fault: the drum-level protection transmitter equals the
    sensed value on every step (same pipeline, same noise draw), so runs without
    a drum-level fault are bit-identical to 0.4.0 (golden hashes)."""
    sim = _sim(noise={"drum_level": {"sigma": 0.003, "tau": 2.0}})
    assert sim.sensors.protected == frozenset({"drum_level", "frequency"})
    diffs = 0
    vals = []
    for _ in range(2000):
        obs = sim.step()
        vals.append(obs.values["drum_level"])
        diffs += obs.values["drum_level"] != sim.sensors.last_protection["drum_level"]
    print(f"\n2000 steps: sensed level std {np.std(vals) * 1e3:.2f} mm (noise on), "
          f"steps where protection != sensed: {diffs}")
    assert np.std(vals) > 0.0
    assert diffs == 0


@pytest.mark.parametrize("kind", ["bias", "stuck"])
def test_level_fault_on_control_transmitter_no_longer_blinds_hihi(kind):
    """The 0.4.0 failure: a fault on the drum-level transmitter fed both the
    level control and the HIHI/LOLO trips, so the drum could overfill without a
    trip. bias: -0.35 m makes control overfeed by more than the +0.3 m trip
    margin (it was -0.2 m, which relied on the level overshooting; under the
    residence-time drum closure the level settles at the bias without overshoot). stuck: the reading is frozen
    and the feed demand is pushed up (a manual feed-valve step) so the level
    climbs while the frozen transmitter shows nothing. Either way HIHI must
    trip the turbine on the protection transmitter at true level > +0.3 m."""
    sim = _sim(three_element=False)
    if kind == "bias":
        sim.sensors.faults["drum_level"] = SensorFault(kind="bias", bias=-0.35, t_start=0.0)
    else:
        sim.sensors.faults["drum_level"] = SensorFault(kind="stuck", t_start=0.0)
        sim.apply_actions({"loop.drum_level.mode": "manual"})
        sim.apply_actions({"fw_valve.manual_cmd": 0.95})
    _steps(sim, 1800, stop=lambda s: s.disc.turbine_trip)
    fo = [c for _, c in sim.engine.first_out]
    print(f"\n{kind}: t={sim.t:.1f} s first_out {fo}; true level "
          f"{sim.last_aux.drum_level_froth:.3f} m, "
          f"sensed {sim.last_obs.values['drum_level']:.3f} m, "
          f"protection {sim.sensors.last_protection['drum_level']:.3f} m, "
          f"rejected {[r.reason for r in sim.rejected]}")
    assert not sim.rejected
    assert fo[:1] == ["DRUM_LVL_HIHI"]
    assert sim.sensors.last_protection["drum_level"] > 0.3
    assert sim.last_obs.values["drum_level"] < 0.3


# ------------------------------------------------------ safety valve (fix 2)

def _overpressure(model, protection_path=None):
    """Stuck drum-pressure transmitter, then loss of the non-vital load at 36 MW:
    the governor closes the throttle, the pressure loop sees a frozen 8 MPa and
    keeps firing. Runs with the simulator's stopping rule (plant dead or envelope
    exit) for <= 600 s. The bus stays alive, so the furnace and the feed pumps do
    too; after a turbine trip (this test's scenario until 2026-12-22) the furnace
    trips with the bus and the pressure cannot rise."""
    sim = _sim(model=model, three_element=model == "astrom_bell", load_mw=36.0,
               protection_path=protection_path)
    sim.sensors.faults["drum_pressure"] = SensorFault(kind="stuck", t_start=0.0)
    _steps(sim, 1.0)
    sim.apply_actions({"loads.nonvital.connect": False})
    p_max, opened = 0.0, False
    for _ in range(int(600 / sim.dt)):
        obs = sim.step()
        if obs.envelope_exit is not None or obs.plant_dead:
            break
        p_max = max(p_max, sim.last_aux.p_drum)
        opened = opened or sim.disc.safety_open
    return sim, p_max, opened


def _table_040(tmp_path):
    src = data.read_text(data.protection_table_path())
    old = src.replace('label: ["SAFETY VALVE", "OPEN"], channel: process}',
                      'label: ["SAFETY VALVE", "OPEN"]}')
    assert old != src
    path = tmp_path / "protection_sv_sensed.yaml"
    path.write_text(old)
    return path


@pytest.mark.parametrize("model", ["astrom_bell", "two_state"])
def test_safety_valve_lifts_on_process_pressure_with_a_stuck_transmitter(tmp_path, model):
    """With the valve on the process pressure it lifts although the transmitter
    is frozen at 8 MPa, and holds the drum at its 8.6 MPa setpoint; the control
    (0.4.0 routing, valve on the sensed value) never lifts and the pressure runs
    past the setpoint until the run ends. 36 MW because the valve holds there in
    both models; from 60 MW the pressure climbs with the valve open once feed is
    reduced (astrom_bell) or lost (two_state)."""
    lift = 8.6e6
    sim, p_max, opened = _overpressure(model)
    sim0, p_max0, opened0 = _overpressure(model, protection_path=_table_040(tmp_path))
    for name, s, p, o in (("process channel", sim, p_max, opened),
                          ("sensed channel (0.4.0)", sim0, p_max0, opened0)):
        print(f"\n{model}, {name}: valve lifted {o}, max true drum pressure {p / 1e6:.3f} MPa, "
              f"sensed {s.last_obs.values['drum_pressure'] / 1e6:.3f} MPa, end t={s.t:.1f} "
              f"dead={s.disc.plant_dead} envelope {s.envelope_exit}")
    assert not sim.rejected and not sim0.rejected
    assert opened and not opened0
    assert p_max < lift + 0.05e6
    assert p_max0 > lift + 0.2e6
    assert sim.envelope_exit is None


# ------------------------------------------------------ envelope guard (fix 1)

def test_astrom_bell_envelope_reasons():
    sim = _sim()
    dr, y = sim.plant.drum, sim.y.tolist()
    assert dr.envelope(y) is None

    def with_(**kw):
        z = list(y)
        for k, v in kw.items():
            z[getattr(dr, k)] = v
        return dr.envelope(z)
    cases = {"p low": with_(i_p=3.0e6), "p high": with_(i_p=12.5e6),
             "vwt >= vt": with_(i_vwt=dr.vt), "level above top": with_(i_vsd=dr.vd),
             "empty": with_(i_vwt=dr.vdc)}
    for k, v in cases.items():
        print(f"{k:16s} -> {v}")
    assert "outside the property fits" in cases["p low"]
    assert "outside the property fits" in cases["p high"]
    assert cases["vwt >= vt"].startswith("drum full")
    assert cases["level above top"].startswith("drum full")
    assert cases["empty"].startswith("drum empty")


def test_two_state_envelope_flags_a_solid_drum():
    sim = _sim(model="two_state", three_element=False)
    dr = sim.plant.drum
    y = sim.y.tolist()
    dr.outputs(y)
    assert dr.envelope(y) is None
    y[dr.i_m] *= 3.0          # 3x the mass in the same 28 m3: no saturated mixture fits
    dr.outputs(y)
    why = dr.envelope(y)
    print(f"\ntwo-state, 3x mass -> {why}")
    assert why is not None


def test_envelope_exit_ends_the_run_at_the_last_valid_state():
    sim = _sim()
    _steps(sim, 1.0)
    t0, h0, o0 = sim.t, sim.state_history_hash, sim.observation_hash
    sim.y[sim.plant.drum.i_p] = 2.9e6      # outside the fits; the step must not accept it
    obs = sim.step()
    print(f"\nexit: {obs.envelope_exit}; t {t0} -> {sim.t}")
    assert obs.envelope_exit is not None and sim.envelope_exit == obs.envelope_exit
    assert sim.last_obs.envelope_exit == obs.envelope_exit
    assert sim.t == t0
    assert (sim.state_history_hash, sim.observation_hash) == (h0, o0)
    with pytest.raises(RuntimeError, match="envelope"):
        sim.step()
    assert sim.run(sim.t + 10.0).envelope_exit == obs.envelope_exit


def test_exception_inside_a_step_is_an_envelope_exit():
    """The 0.4.0 crash: a sub-step evaluated a property fit at p <= 0 and the
    ValueError ended the caller's whole job."""
    sim = _sim()
    _steps(sim, 1.0)

    def boom(*a, **k):
        raise ValueError("math domain error")
    sim.plant.deriv = boom
    obs = sim.step()
    print(f"\nexit: {obs.envelope_exit}")
    assert obs.envelope_exit == "integration failed: ValueError: math domain error"


def test_run_stops_at_an_envelope_exit():
    sim = _sim()
    sim.y[sim.plant.drum.i_p] = 12.5e6
    obs = sim.run(100.0)
    assert obs.envelope_exit is not None and sim.t == 0.0
