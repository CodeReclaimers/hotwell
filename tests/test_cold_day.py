"""A cold day with the reboiler, in 4 h parts (slow)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cold_day  # noqa: E402


@pytest.mark.slow
@pytest.mark.parametrize("start_h", cold_day.STARTS_H)
@pytest.mark.parametrize("fidelity", sorted(cold_day.FIDELITIES))
def test_cold_day(fidelity, start_h):
    r = cold_day.run_part(fidelity, start_h)
    cold_day.print_part(r)
    assert cold_day.part_ok(r)
