"""24 h with solar field, battery, clouds and an operator plan (slow)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import quiet_day  # noqa: E402
import solar_day  # noqa: E402

from hotwell.sensors import known_instruments  # noqa: E402


def test_noise_preset_covers_every_instrument():
    assert set(quiet_day.QUIET_DAY_SENSOR_NOISE) == known_instruments()


def test_plan_stays_inside_the_battery():
    target, start = solar_day.make_plan(solar_day.config("two_state_1e", False, 0.0))
    print(target.round(1), f"start charge {start:.3f}")
    assert len(target) == 24 and 0.1 < start < 0.9
    assert 36.0 < target.min() and target.max() < 60.0


@pytest.mark.slow
@pytest.mark.parametrize("fidelity", sorted(quiet_day.FIDELITIES))
def test_solar_day(fidelity):
    r = solar_day.run_day(fidelity)
    solar_day.print_day(r)
    assert solar_day.day_ok(r)
    assert r["hi"]["battery_charge"] <= 0.905 and r["lo"]["battery_charge"] >= 0.095
