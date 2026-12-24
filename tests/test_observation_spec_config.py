"""The instrument list depends on the configuration: optional equipment brings
its own instruments, and without it nothing changes.

No optional equipment has instruments yet, so these tests register an invented
one ("demo") for their own duration.
"""
import numpy as np
import pytest

from hotwell import rng, sensors
from hotwell.plant import Plant, load_config
from hotwell.scenario import Scenario, ScenarioEvent, load_scenario
from hotwell.sensors import (
    OBSERVATION_SPEC,
    InstrumentSpec,
    Observation,
    observation_bytes,
    observation_spec,
)
from hotwell.simulator import Simulator

DEMO = InstrumentSpec("demo_power", "W", 0.0, 1.0e6, 1.0, "invented instrument")
BASE = tuple(s.name for s in OBSERVATION_SPEC)


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.setitem(sensors.OPTIONAL_INSTRUMENTS, "demo", (DEMO,))
    monkeypatch.setitem(rng._IDS, "sensor.demo_power", 999999)
    truth = Plant.truth

    def with_demo(self, t, y, aux, disc):
        return {**truth(self, t, y, aux, disc), "demo_power": 1234.0}
    monkeypatch.setattr(Plant, "truth", with_demo)


def _cfg(enabled=None):
    cfg = load_config()
    cfg["sensors"]["noise"] = {"drum_level": {"sigma": 3e-3, "tau": 1.0}}
    if enabled is not None:
        cfg["demo"] = {"enabled": enabled}
    return cfg


def _run(cfg, scenario=None, steps=40):
    sim = Simulator(cfg, scenario=scenario, seed=7)
    sim.initialize_steady_state(60.0)
    for _ in range(steps):
        sim.step()
    return sim


def _fault_on_demo():
    ev = ScenarioEvent(0.5, "sensor_fault", {"target": "demo_power", "kind": "bias", "bias": 5.0})
    return Scenario("demo", 7, 60.0, "islanded", (ev,), 2.0)


def test_shipped_configuration_has_the_fixed_list():
    assert observation_spec(load_config()) == OBSERVATION_SPEC


@pytest.mark.parametrize("enabled", [None, False])
def test_equipment_absent_or_off_adds_nothing(demo, enabled):
    assert observation_spec(_cfg(enabled)) == OBSERVATION_SPEC
    assert tuple(_run(_cfg(enabled), steps=1).last_obs.values) == BASE


def test_equipment_on_appends_its_instruments(demo):
    assert observation_spec(_cfg(True)) == OBSERVATION_SPEC + (DEMO,)
    obs = _run(_cfg(True), steps=1).last_obs
    assert tuple(obs.values) == BASE + ("demo_power",)
    assert obs.values["demo_power"] == 1234.0


def test_optional_instrument_changes_no_other_reading(demo):
    off, on = _run(_cfg(False)), _run(_cfg(True))
    print("state hash", off.state_history_hash[:16], on.state_history_hash[:16])
    assert off.state_history_hash == on.state_history_hash
    assert off.last_obs.values == {k: on.last_obs.values[k] for k in BASE}


def test_observation_hash_covers_optional_instruments(demo):
    vals = {n: float(i) for i, n in enumerate(BASE)}
    base = observation_bytes(Observation(0.0, vals, [], {}))
    a = observation_bytes(Observation(0.0, {**vals, "demo_power": 1.0}, [], {}))
    b = observation_bytes(Observation(0.0, {"demo_power": 2.0, **vals}, [], {}))
    n = 8 * len(BASE)
    assert base == np.arange(len(BASE), dtype=np.float64).tobytes() + b"#"
    assert a[:n] == b[:n] == base[:n]
    assert (a[n:n + 8], b[n:n + 8]) == (np.float64(1.0).tobytes(), np.float64(2.0).tobytes())


def test_fault_on_an_optional_instrument(demo):
    obs = _run(_cfg(True), _fault_on_demo()).last_obs
    assert obs.values["demo_power"] == 1239.0


def test_fault_on_an_instrument_the_plant_lacks_is_refused(demo):
    with pytest.raises(ValueError, match="demo_power"):
        Simulator(_cfg(False), scenario=_fault_on_demo())


def test_scenario_file_may_name_an_optional_instrument(demo, tmp_path):
    f = tmp_path / "s.yaml"
    f.write_text("name: s\ninit: {load_mw: 60}\nend: {max_t: 1}\nevents:\n"
                 "  - {t: 0, type: sensor_fault, target: demo_power, kind: stuck}\n")
    assert load_scenario(f).events[0].params["target"] == "demo_power"
    f.write_text(f.read_text().replace("demo_power", "nonsense"))
    with pytest.raises(ValueError, match="nonsense"):
        load_scenario(f)
