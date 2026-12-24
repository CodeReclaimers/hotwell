"""Optional battery on the bus and its controller (stage 1, step 3)."""
import numpy as np
import pytest

from hotwell.components.battery import Battery, BatteryParams
from hotwell.plant import load_config
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import Simulator

MODELS = ("two_state", "astrom_bell")
DT = 0.05


def _cfg(model="two_state", battery=True, charge=0.5):
    cfg = load_config()
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    cfg["solar"]["enabled"] = True
    cfg["battery"]["enabled"] = battery
    cfg["battery"]["charge_init"] = charge
    return cfg


def _sim(cfg, events=(), hour=0.0, load=60.0):
    sc = Scenario("batt", 3, load, "islanded", tuple(events), 1e5, start_hour=hour)
    sim = Simulator(cfg, scenario=sc)
    sim.initialize_steady_state(load)
    return sim


def _trace(sim, seconds, *names):
    out = []
    for _ in range(round(seconds / DT)):
        v = sim.step().values
        out.append([v[n] for n in names])
    return np.array(out)


def _params(**kw):
    return BatteryParams.from_config({**load_config()["battery"], "enabled": True, **kw})


CLOUD = ScenarioEvent(60.0, "cloud", {"depth": 1.0, "ramp_s": 30.0, "duration_s": 3600.0})


# ------------------------------------------------------------------ off

def test_battery_is_off_in_the_shipped_plant_and_needs_the_solar_section():
    cfg = load_config()
    assert cfg["battery"]["enabled"] is False
    cfg["battery"]["enabled"] = True
    with pytest.raises(ValueError, match="solar"):
        Simulator(cfg)


def test_battery_actions_are_refused_without_one():
    sim = _sim(_cfg(battery=False))
    sim.step({"battery.gen_target_mw": 50.0, "battery.connect": True,
              "loop.battery.mode": "manual", "battery.power_mw": 1.0})
    assert len(sim.rejected) == 4
    assert "battery_power" not in sim.last_obs.values


# --------------------------------------------------------------- battery

def test_energy_balance_includes_the_losses():
    b = Battery(_params(), DT)
    e0 = b.energy
    p_in = p_out = 0.0
    for k in range(round(7200 / DT)):
        b.step(-15e6 if k * DT < 3600 else 12e6)
        if b.power < 0:
            p_in -= b.power * DT
        else:
            p_out += b.power * DT
    want = e0 + 0.95 * p_in - p_out / 0.95
    print(f"in {p_in / 3.6e9:.3f} MWh, out {p_out / 3.6e9:.3f} MWh, "
          f"stored change {(b.energy - e0) / 3.6e9:+.4f}, expected {(want - e0) / 3.6e9:+.4f}")
    assert b.energy == pytest.approx(want, rel=1e-9)


@pytest.mark.parametrize("cmd, start, end", [(-20e6, 0.8, 0.9), (20e6, 0.2, 0.1)])
def test_charge_limits_hold_and_power_fades_out(cmd, start, end):
    b = Battery(_params(charge_init=start), DT)
    p = []
    for _ in range(round(3 * 3600 / DT)):
        b.step(cmd)
        p.append(b.power)
    p = np.array(p)
    print(f"charge {b.charge:.4f}, final power {p[-1] / 1e6:+.3f} MW, "
          f"largest step after 10 s {np.abs(np.diff(p[200:])).max() / 1e3:.1f} kW")
    assert abs(p[round(60 / DT)]) == pytest.approx(20e6, rel=1e-6)
    assert b.charge == pytest.approx(end, abs=1e-3) and 0.1 <= b.charge <= 0.9
    assert np.abs(np.diff(p[200:])).max() < 5e3


def test_power_limit():
    b = Battery(_params(), DT)
    for _ in range(200):
        b.step(50e6)
    assert b.power == pytest.approx(20e6, rel=1e-6)


# ------------------------------------------------------------- automatic

def test_starts_idle_and_steady():
    sim = _sim(_cfg(), hour=12.0)
    tr = _trace(sim, 60, "battery_power", "mw_out", "frequency")
    assert np.abs(tr[:, 0]).max() <= 2e5
    assert np.abs(tr[:, 1] - 36e6).max() <= 2e5 and np.abs(tr[:, 2] - 60).max() < 0.025


@pytest.mark.parametrize("model", MODELS)
def test_full_cloud_with_the_battery_does_not_shed_load(model):
    sim = _sim(_cfg(model), [CLOUD], hour=12.0)
    tr = _trace(sim, 600, "frequency", "mw_out", "battery_power")
    print(f"{model}: f min {tr[:, 0].min():.2f} Hz, generator {tr[:, 1].min() / 1e6:.1f} to "
          f"{tr[:, 1].max() / 1e6:.1f} MW, battery to {tr[:, 2].max() / 1e6:.1f} MW")
    assert sim.disc.nonvital_connected
    assert tr[:, 0].min() > 59.5                       # not even the low-frequency alarm
    assert tr[:, 2].max() == pytest.approx(20e6, abs=2e5)
    assert tr[:, 1].max() < 41e6


@pytest.mark.parametrize("model", MODELS)
def test_empty_battery_leaves_the_cloud_to_the_generator(model):
    f = {}
    for name, cfg in (("empty", _cfg(model, charge=0.1)), ("none", _cfg(model, battery=False))):
        f[name] = _trace(_sim(cfg, [CLOUD], hour=12.0), 130, "frequency").min()
    print(f"{model}: {f}")
    assert f["empty"] == pytest.approx(f["none"], abs=0.02)


@pytest.mark.parametrize("model", MODELS)
def test_generator_moves_to_a_new_target_at_the_ramp_rate(model):
    """The operator lowers the target 6 MW and moves the governor with it. The
    battery takes the difference, the ramp takes 60 s, and frequency settles."""
    sim = _sim(_cfg(model), load=56.0)
    sim.step({"battery.gen_target_mw": 50.0, "governor.load_ref_mw": 50.0})
    tr = _trace(sim, 900, "mw_out", "battery_power", "frequency")
    at = {t: tr[round(t / DT) - 1, 0] / 1e6 for t in (30, 60, 120, 900)}
    late = tr[-round(300 / DT):, 2]
    print(f"{model}: generator {at}, f late {late.min():.2f} to {late.max():.2f}")
    assert at[30] == pytest.approx(53.0, abs=0.3)
    assert at[120] == pytest.approx(50.0, abs=0.2) and at[900] == pytest.approx(50.0, abs=0.2)
    assert tr[-1, 1] == pytest.approx(6e6, abs=3e5)
    assert np.abs(late - 60.0).max() <= 0.03


@pytest.mark.parametrize("model", MODELS)
def test_controller_and_governor_do_not_fight(model):
    """Governor left at 56 MW while the battery holds the generator at 50 MW: the
    frequency settles off 60 Hz by the droop (6 MW at 20 MW/Hz) and stays still."""
    sim = _sim(_cfg(model), load=56.0)
    sim.step({"battery.gen_target_mw": 50.0})
    f = _trace(sim, 1200, "frequency")[-round(300 / DT):, 0]
    print(f"{model}: {f.min():.2f} to {f.max():.2f} Hz")
    assert f.mean() == pytest.approx(60.3, abs=0.03) and np.ptp(f) <= 0.03


# ---------------------------------------------------------------- manual

def test_manual_starts_at_the_present_power_and_auto_returns_without_a_jump():
    sim = _sim(_cfg(), load=56.0)
    sim.step({"battery.gen_target_mw": 50.0, "governor.load_ref_mw": 50.0})
    _trace(sim, 200, "battery_power")
    sim.step({"battery.power_mw": 3.0})
    assert "auto" in sim.rejected[-1].reason
    sim.step({"loop.battery.mode": "manual"})
    held = _trace(sim, 60, "battery_power")[:, 0]
    assert held.min() >= 5.8e6 and held.max() <= 6.2e6
    sim.step({"battery.power_mw": -4.0})
    p = _trace(sim, 200, "battery_power")[:, 0]
    print(f"manual: {p[0] / 1e6:.1f} -> {p[-1] / 1e6:.1f} MW, "
          f"at 50 s {p[round(50 / DT)] / 1e6:.1f} MW")
    assert p[-1] == pytest.approx(-4e6, abs=1e5)
    assert p[round(50 / DT)] == pytest.approx(1e6, abs=3e5)          # 0.1 MW/s
    sim.step({"loop.battery.mode": "auto"})
    back = _trace(sim, 300, "battery_power", "mw_out")
    assert np.abs(np.diff(back[:, 0])).max() <= 2.01e5               # two meter steps
    assert back[-1, 1] == pytest.approx(50e6, abs=3e5)


def test_dead_bus_disconnects_and_reconnecting_is_smooth():
    sim = _sim(_cfg(), load=56.0)
    sim.step({"battery.connect": False})
    assert _trace(sim, 10, "battery_power")[-1, 0] == 0.0
    sim.step({"battery.gen_target_mw": 50.0, "governor.load_ref_mw": 50.0})
    sim.step({"battery.connect": True})
    p = _trace(sim, 120, "battery_power")[:, 0]
    assert np.abs(np.diff(p)).max() <= 2.01e5 and p[-1] == pytest.approx(6e6, abs=4e5)
    sim.step({"trips.manual_turbine": True})
    obs = sim.step()
    assert obs.values["battery_power"] == 0.0 and obs.indications["battery_connected"] is False
    sim.step({"battery.connect": True})
    assert "bus deenergized" in sim.rejected[-1].reason


@pytest.mark.parametrize("model", MODELS)
@pytest.mark.parametrize("p_mw, shed", [(12.0, False), (16.0, True), (-20.0, False)])
def test_sudden_loss_of_the_battery(model, p_mw, shed):
    """Limits found by `scripts/solar_day.py loss`: discharging 12 MW can be lost
    without load shed, 16 MW cannot; losing a charging battery is harmless."""
    sim = _sim(_cfg(model), load=50.0)
    sim.step({"loop.battery.mode": "manual"})
    sim.step({"battery.power_mw": p_mw})
    # the generator is held at 50 MW by moving the load with the battery
    nv = sim.plant.loads.nonvital
    base = nv.p0
    for _ in range(round(900 / DT)):
        nv.p0 = base + sim.battery.power
        sim.step()
    assert sim.battery.power == pytest.approx(p_mw * 1e6, rel=1e-3)
    assert sim.last_obs.values["mw_out"] == pytest.approx(50e6, abs=1.1e6)
    sim.step({"battery.connect": False})
    f = _trace(sim, 60, "frequency")
    print(f"{model} {p_mw:+.0f} MW lost: {f.min():.2f} to {f.max():.2f} Hz")
    assert sim.disc.nonvital_connected is not shed
    assert not sim.disc.turbine_trip


@pytest.mark.parametrize("key, value", [
    ("p_max", 0.0), ("energy_mwh", -1.0), ("efficiency", 1.2), ("charge_min", 0.95),
    ("charge_init", 0.95), ("tau", 0.0), ("ramp", 0.0), ("fade", 0.0)])
def test_bad_battery_settings_are_refused_even_when_off(key, value):
    cfg = load_config()
    cfg["battery"][key] = value
    with pytest.raises(ValueError, match=key):
        Simulator(cfg)
