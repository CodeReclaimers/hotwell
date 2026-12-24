"""Optional solar field, clouds, clock and daily load (stage 1, step 2)."""
import numpy as np
import pytest

from hotwell.components.solar import SolarParams, clear_sky_irradiance
from hotwell.plant import load_config
from hotwell.recorder import ActionRecorder
from hotwell.scenario import Scenario, ScenarioEvent, load_scenario
from hotwell.simulator import Simulator

MODELS = ("two_state", "astrom_bell")
SOLAR_NAMES = {"sunlight", "solar_power", "bus_load"}
DAY = ((0, 46), (4, 40), (6, 42), (9, 56), (16, 56), (18.5, 66), (21, 66), (24, 46))


def _cfg(model="two_state", solar=True, random_depth=0.0):
    cfg = load_config()
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = model == "astrom_bell"
    cfg["solar"]["enabled"] = solar
    cfg["solar"]["random_clouds"]["depth"] = random_depth
    return cfg


def _sim(cfg, events=(), hour=0.0, load=60.0, seed=3, max_t=1e5, daily=()):
    sc = Scenario("solar", seed, load, "islanded", tuple(events), max_t,
                  start_hour=hour, daily_load=daily)
    sim = Simulator(cfg, scenario=sc)
    sim.initialize_steady_state(load)
    return sim


def _trace(sim, seconds, *names):
    out = []
    for _ in range(round(seconds / sim.dt)):
        v = sim.step().values
        out.append([v[n] for n in names])
    return np.array(out)


def _cloud(t, depth, ramp_s, duration_s):
    return ScenarioEvent(t, "cloud", {"depth": depth, "ramp_s": ramp_s, "duration_s": duration_s})


# ------------------------------------------------------------------ off

def test_solar_is_off_in_the_shipped_plant():
    assert load_config()["solar"]["enabled"] is False
    sim = _sim(load_config())
    assert not SOLAR_NAMES & set(sim.last_obs.values)
    assert "solar_connected" not in sim.last_obs.indications


def test_a_config_without_the_section_runs_as_before():
    cfg = load_config()
    del cfg["solar"]
    a, b = _sim(cfg), _sim(load_config())
    _trace(a, 5, "mw_out")
    _trace(b, 5, "mw_out")
    assert a.state_history_hash == b.state_history_hash
    assert a.observation_hash == b.observation_hash


def test_field_at_night_leaves_the_plant_state_untouched():
    a, b = _sim(_cfg(solar=False)), _sim(_cfg(solar=True))
    _trace(a, 10, "mw_out")
    _trace(b, 10, "mw_out")
    print("state hash", a.state_history_hash[:16], b.state_history_hash[:16])
    assert a.state_history_hash == b.state_history_hash


def test_optional_instruments_have_streams_and_actions_have_schemas():
    from hotwell.actions import OPTIONAL_ACTIONS, check_schema
    from hotwell.rng import STREAM_IDS
    from hotwell.sensors import OPTIONAL_INSTRUMENTS
    assert {s.name for s in OPTIONAL_INSTRUMENTS["solar"]} == SOLAR_NAMES
    assert all(f"sensor.{s.name}" in STREAM_IDS
               for specs in OPTIONAL_INSTRUMENTS.values() for s in specs)
    assert set(OPTIONAL_ACTIONS) <= set(OPTIONAL_INSTRUMENTS)
    assert check_schema("solar.limit_mw", 41.0) and not check_schema("solar.limit_mw", 5.0)


def test_solar_actions_and_clouds_are_refused_without_a_field():
    sim = _sim(_cfg(solar=False))
    sim.step({"solar.limit_mw": 5.0, "solar.connect": True})
    assert len(sim.rejected) == 2
    with pytest.raises(ValueError, match="cloud"):
        _sim(_cfg(solar=False), [_cloud(1.0, 0.5, 10.0, 10.0)])


# ------------------------------------------------------------------ sun

def test_clear_day():
    p = SolarParams.from_config(_cfg()["solar"])
    h = np.arange(1440) / 60.0
    g = np.array([clear_sky_irradiance(p, x) for x in h])
    hours = np.minimum(1.0, g / p.g_rated).sum() / 60.0
    print(f"noon {g.max():.1f} W/m2, {hours:.2f} h at rated output, "
          f"daylight {(g > 0).sum() / 60:.1f} h")
    assert g[0] == 0.0 and h[g.argmax()] == 12.0
    assert hours == pytest.approx(7.31, abs=0.03)      # the sizing study's value
    # Haurwitz (1945) clear-sky formula, equinox noon and 30 deg elevation
    for sin_el, ref in ((0.819, 837.0), (0.5, 488.0)):
        assert 1050.0 * sin_el ** 1.15 == pytest.approx(ref, rel=0.04)


def test_generator_supplies_load_minus_solar():
    sim = _sim(_cfg(), hour=12.0, load=60.0)
    v = sim.last_obs.values
    print({k: round(v[k] / 1e6, 2) for k in ("bus_load", "solar_power", "mw_out")})
    assert v["bus_load"] == pytest.approx(60e6, abs=1e5)
    assert v["solar_power"] == pytest.approx(24e6, abs=1e5)
    assert v["mw_out"] == pytest.approx(36e6, abs=1e5)
    tr = _trace(sim, 60, "mw_out", "frequency", "bus_load", "solar_power")
    assert np.abs(tr[:, 0] + tr[:, 3] - tr[:, 2]).max() <= 1.5e5     # rounding of three meters
    assert np.abs(tr[:, 1] - 60.0).max() < 0.025


# --------------------------------------------------------------- clouds

def test_scripted_cloud_shape_and_field_lag():
    sim = _sim(_cfg(), [_cloud(10.0, 0.5, 20.0, 30.0)], hour=12.0)
    tr = _trace(sim, 120, "sunlight", "solar_power")
    s = tr[:, 0] / tr[0, 0]
    at = {t: s[round(t / sim.dt) - 1] for t in (10, 20, 30, 45, 60, 70, 80, 110)}
    print({t: round(float(x), 3) for t, x in at.items()})
    for t, want in ((10, 1.0), (20, 0.75), (30, 0.5), (45, 0.5), (60, 0.5), (70, 0.75),
                    (80, 1.0), (110, 1.0)):
        assert at[t] == pytest.approx(want, abs=0.005)
    p = tr[:, 1] / tr[0, 1]
    assert p[round(30 / sim.dt)] > 0.7          # the field lags the light sensor
    assert 0.55 < p.min() < 0.75


@pytest.mark.parametrize("model", MODELS)
def test_sudden_loss_of_all_solar_sheds_load(model):
    """Without the array's crossing time the cloud is the sizing study's load ramp
    (24 MW in 30 s), and the result is the same: load shed near 58.73 Hz."""
    cfg = _cfg(model)
    cfg["solar"]["tau_field"] = 1e-3
    sim = _sim(cfg, [_cloud(60.0, 1.0, 30.0, 3600.0)], hour=12.0)
    f = _trace(sim, 120, "frequency")
    print(f"{model}: f min {f.min():.2f} Hz")
    assert not sim.disc.nonvital_connected
    assert f.min() == pytest.approx(58.74, abs=0.03)


@pytest.mark.parametrize("model", MODELS)
def test_full_cloud_brings_the_plant_to_the_load_shed_limit(model):
    """With the 60 s crossing time the same cloud ends within 0.1 Hz of the shed
    setpoint (58.8 Hz): just above it in one drum model, just below in the other."""
    sim = _sim(_cfg(model), [_cloud(60.0, 1.0, 30.0, 3600.0)], hour=12.0)
    f = _trace(sim, 240, "frequency")
    print(f"{model}: f min {f.min():.2f} Hz, non-vital {sim.disc.nonvital_connected}")
    assert 58.7 < f.min() < 58.9


def test_random_clouds_are_shared_by_a_run_and_its_fault_twin():
    fault = ScenarioEvent(5.0, "sensor_fault", {"target": "solar_power", "kind": "stuck"})
    a = _sim(_cfg(random_depth=0.7), hour=10.0)
    b = _sim(_cfg(random_depth=0.7), [fault], hour=10.0)
    ta, tb = _trace(a, 900, "sunlight", "solar_power"), _trace(b, 900, "sunlight", "solar_power")
    print(f"sunlight {ta[:, 0].min():.0f} to {ta[:, 0].max():.0f} W/m2")
    assert (ta[:, 0] == tb[:, 0]).all() and (ta[:, 1] != tb[:, 1]).any()
    assert np.ptp(ta[:, 0]) > 50.0


def test_random_cloud_factor_stays_in_range():
    from hotwell.components.solar import SolarField
    from hotwell.rng import StreamBank
    p = SolarParams.from_config(_cfg(random_depth=0.7)["solar"])
    f = SolarField(p, StreamBank(1), 0.05)
    f.reset(12.0)
    c = []
    for k in range(400_000):
        f.advance(12.0, 24e6)
        if k % 20 == 0:
            c.append(f.cloud)
    c = np.array(c)
    print(f"cloud factor: min {c.min():.3f}, mean {c.mean():.3f}, max {c.max():.3f}, "
          f"share below 0.6: {(c < 0.6).mean():.2f}")
    assert c.min() >= 0.3 and c.max() <= 1.0 and c.min() < 0.4 and c.max() > 0.98


# ------------------------------------------------------------- operator

def test_limit_and_reconnect_move_at_the_inverter_rate():
    sim = _sim(_cfg(), hour=12.0)
    sim.step({"solar.limit_mw": 12.0})
    p = _trace(sim, 10, "solar_power")[:, 0]
    step = np.abs(np.diff(p)).max()
    print(f"after 10 s {p[-1] / 1e6:.1f} MW, largest step {step / 1e6:.2f} MW")
    assert p[-1] == pytest.approx(12e6, abs=1e5)
    assert step <= 24e6 * 0.1 * 0.05 + 1.01e5       # rate limit + meter resolution
    sim.step({"solar.connect": False})
    assert _trace(sim, 10, "solar_power")[-1, 0] == 0.0
    assert sim.last_obs.indications["solar_connected"] is False


def test_a_dead_bus_disconnects_the_field():
    sim = _sim(_cfg(), hour=12.0)
    sim.step({"trips.manual_turbine": True})
    obs = sim.step()
    assert obs.values["solar_power"] == 0.0 and obs.values["bus_load"] == 0.0
    assert obs.indications["solar_connected"] is False
    sim.step({"solar.connect": True})
    assert "bus deenergized" in sim.rejected[-1].reason


# ---------------------------------------------------- clock, daily load

def test_daily_load_is_followed_and_repeats_after_midnight():
    sim = _sim(_cfg(), hour=23.9, load=float(np.interp(23.9, *zip(*DAY, strict=True))), daily=DAY)
    t = _trace(sim, 720, "bus_load", "frequency")
    end = np.interp(0.1, *zip(*DAY, strict=True))
    print(f"bus load {t[0, 0] / 1e6:.2f} -> {t[-1, 0] / 1e6:.2f} MW, curve {end:.2f} MW")
    # the load falls slightly with frequency, and the pumps' draw with flow
    assert t[-1, 0] / 1e6 == pytest.approx(end, abs=0.4)
    assert sim.clock_hour == pytest.approx(0.1, abs=1e-6)


def test_scenario_file_with_clock_daily_load_and_cloud_replays(tmp_path):
    f = tmp_path / "day.yaml"
    f.write_text("name: day\nseed: 4\ninit: {start_hour: 12.0}\n"
                 "daily_load: [[0, 46], [12, 56], [24, 46]]\nend: {max_t: 60}\nevents:\n"
                 "  - {t: 5, type: cloud, depth: 0.4, ramp_s: 10, duration_s: 20}\n")
    sc = load_scenario(f)
    assert (sc.load_mw, sc.start_hour) == (56.0, 12.0)
    sim = Simulator.from_scenario(f, _cfg(random_depth=0.5))
    rec = ActionRecorder(sim)
    while sim.t < 60.0 - 0.01:
        rec.step({"solar.limit_mw": 15.0} if abs(sim.t - 30.0) < 0.01 else None)
    g = rec.to_yaml(tmp_path / "rec.yaml")
    twin = Simulator.from_scenario(g, _cfg(random_depth=0.5))
    twin.run()
    assert twin.observation_hash == sim.observation_hash
    assert twin.state_history_hash == sim.state_history_hash


@pytest.mark.parametrize("change, match", [
    ("daily_load: [[0, 46], [24, 50]]", "midnight"),
    ("daily_load: [[1, 46], [24, 46]]", "0 to 24"),
    ("daily_load: [[0, 46], [9, 50], [8, 50], [24, 46]]", "increas"),
    ("daily_load: [[0, 46], [24, 46]]\ninit: {load_mw: 60}", "load_mw"),
    ("init: {load_mw: 60, start_hour: 24.5}", "start_hour"),
    ("init: {load_mw: 60}\nevents: [{t: 0, type: cloud, depth: 1.5, ramp_s: 1, duration_s: 1}]",
     "depth"),
    ("init: {load_mw: 60}\nevents: [{t: 0, type: cloud, depth: 0.5, ramp_s: 1}]", "duration_s"),
    ("daily_load: [[0, 46], [24, 46]]\nevents: [{t: 0, type: set_load, target: nonvital, p0: 1}]",
     "daily_load"),
])
def test_bad_scenarios_are_refused(tmp_path, change, match):
    f = tmp_path / "bad.yaml"
    f.write_text(f"name: bad\nend: {{max_t: 1}}\n{change}\n")
    with pytest.raises(ValueError, match=match):
        load_scenario(f)


@pytest.mark.parametrize("key, value", [
    ("p_rated", -1.0), ("latitude_deg", 95.0), ("day_of_year", 0), ("tau_field", 0.0),
    ("rate", 0.0), ("g_rated", 0.0)])
def test_bad_solar_settings_are_refused_even_when_off(key, value):
    cfg = _cfg(solar=False)
    cfg["solar"][key] = value
    with pytest.raises(ValueError, match=key):
        Simulator(cfg)
