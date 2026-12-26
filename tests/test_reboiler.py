"""Reboiler component (docs/design/reboiler.md): physics of the two sides, alone."""
import math

import pytest

from hotwell import steam_properties as sp
from hotwell.components.reboiler import Reboiler, ReboilerParams
from hotwell.data import baseline_config_path, read_text
from hotwell.state import StateRegistry

P_DRUM = 8.0e6
P_DA = 0.15e6


def params(**kw) -> ReboilerParams:
    import yaml
    d = dict(yaml.safe_load(read_text(baseline_config_path()))["reboiler"])
    d.update(enabled=True, **kw)
    return ReboilerParams.from_config(d)


def make(**kw):
    reg = StateRegistry()
    r = Reboiler(params(**kw), reg)
    r.finalize_design(P_DRUM, sp.h_g(P_DRUM), P_DA)
    return r, reg


def flows(r, y, q_demand=10e6, **kw):
    kw.setdefault("drain_x", r.drain_x_design)
    return r.flows(y.tolist(), P_DRUM, sp.h_g(P_DRUM), P_DA, q_demand, **kw)


def steady(r, reg, q):
    y = reg.initial_vector()
    x, xd = r.steady_init(y, P_DRUM, sp.h_g(P_DRUM), P_DA, q)
    return y, xd


@pytest.mark.parametrize("q", [0.0, 2e6, 5e6, 10e6])
def test_steady_state_balances(q):
    r, reg = make()
    y, xd = steady(r, reg, q)
    f = flows(r, y, q, drain_x=xd)
    ydot = [0.0] * reg.n
    r.derivatives(y.tolist(), ydot, f, r.p.t_feed)
    print(f"{q / 1e6:.0f} MW: main steam {f.m_steam:.3f} kg/s, tube {f.p_tube / 1e6:.3f} MPa, "
          f"drains {f.m_drain:.3f} at {f.h_drain / 1e3:.0f} kJ/kg, customer {f.m_heat:.3f} kg/s; "
          f"dp/dt {ydot[r.i_p]:.2e} Pa/s, dM/dt {ydot[r.i_m]:.2e} kg/s")
    assert f.q == pytest.approx(q, rel=1e-9, abs=1e-3)
    assert abs(ydot[r.i_p]) < 1e-3
    assert abs(ydot[r.i_m]) < 1e-9
    # first law on the main-steam side
    assert f.m_steam * (sp.h_g(P_DRUM) - f.h_drain) == pytest.approx(f.q, abs=1e-3)


def test_heat_transfer_needs_a_temperature_difference():
    """Q = UA dT: half the surface needs twice the difference, so the tube side
    runs hotter for the same duty. That is the sign of fouling."""
    r, reg = make()
    y, _ = steady(r, reg, 10e6)
    clean, foul = flows(r, y), flows(r, y, ua_factor=0.5)
    t_s = sp.tsat_mid(y[r.i_p])
    d1, d2 = sp.tsat_mid(clean.p_tube) - t_s, sp.tsat_mid(foul.p_tube) - t_s
    print(f"difference {d1:.2f} K clean, {d2:.2f} K with half the UA; "
          f"tube pressure {clean.p_tube / 1e6:.3f} -> {foul.p_tube / 1e6:.3f} MPa")
    assert d2 == pytest.approx(2.0 * d1, rel=0.05)


def test_tube_pressure_stops_at_the_reducing_station_limit():
    """With almost no surface the steam cannot condense; the flow falls and the
    pressure stays at the limit instead of leaving the property range."""
    r, reg = make()
    y, _ = steady(r, reg, 10e6)
    f = flows(r, y, ua_factor=0.05)
    print(f"tube {f.p_tube / 1e6:.3f} MPa, main steam {f.m_steam:.2f} kg/s, Q {f.q / 1e6:.2f} MW")
    assert f.p_tube == pytest.approx(r.p.p_tube_max)
    assert 0.0 < f.m_steam < 1.0


def test_flooded_tubes_stop_the_heat():
    r, reg = make()
    y, _ = steady(r, reg, 10e6)
    q = []
    for lev in (0.5, 0.85, 0.95, 1.0):
        y[r.i_m] = r.mass_at(lev)
        q.append(flows(r, y).q)
    print("Q [MW] at level 0.50, 0.85, 0.95, 1.00 m:", [round(v / 1e6, 2) for v in q])
    assert q[0] == pytest.approx(10e6, rel=1e-6)
    assert q[2] < q[1] <= q[0] * (1 + 1e-9)
    assert q[3] == pytest.approx(0.0, abs=1.0)


def test_customer_flow_fades_out_below_the_minimum_pressure():
    r, reg = make()
    y, _ = steady(r, reg, 10e6)
    m = []
    for p in (0.6e6, 0.3e6, 0.2e6, r.p.p_heat_min):
        y[r.i_p] = p
        m.append(flows(r, y).m_heat)
    print("customer steam [kg/s] at 0.6, 0.3, 0.2 MPa and the minimum:", m)
    assert m[0] > 0.0 and m[-1] == 0.0
    assert m[2] < m[1]


def _run(r, reg, y, t_end, dt=0.05, valve=None, xd=None, q=10e6, **kw):
    """RK4 with a frozen supply valve position."""
    import numpy as np
    trace = []
    y = y.copy()
    if valve is not None:
        y[r.valve.i_x] = valve

    def f(z):
        yd = [0.0] * reg.n
        r.derivatives(z.tolist(), yd, flows(r, z, q, drain_x=xd, **kw), r.p.t_feed)
        return np.array(yd)
    for _ in range(round(t_end / dt)):
        k1 = f(y)
        k2 = f(y + 0.5 * dt * k1)
        k3 = f(y + 0.5 * dt * k2)
        k4 = f(y + dt * k3)
        y = y + dt / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
        trace.append(y[r.i_p])
    return y, trace


def test_pressure_is_bounded_whatever_the_operator_does():
    """Demand gone with the valve open, and supply gone with demand on: both ends
    must settle inside the property range (0.1-2.0 MPa)."""
    r, reg = make()
    y0, xd = steady(r, reg, 10e6)
    hi, t_hi = _run(r, reg, y0, 1200.0, valve=1.0, xd=1.0, q=0.0)
    lo, t_lo = _run(r, reg, y0, 1200.0, valve=0.0, xd=xd, q=10e6)
    print(f"no demand, valve open: max {max(t_hi) / 1e6:.3f} MPa (limit {r.p.p_tube_max / 1e6}); "
          f"no supply: min {min(t_lo) / 1e6:.3f} MPa (minimum {r.p.p_heat_min / 1e6})")
    assert max(t_hi) <= r.p.p_tube_max * (1 + 1e-6)
    assert min(t_lo) >= r.p.p_heat_min * (1 - 1e-6)


def test_stored_heat_sets_the_rate_of_pressure_change():
    """Losing a 10 MW supply drops the shell temperature at Q / C."""
    r, reg = make()
    y0, xd = steady(r, reg, 10e6)
    y, _ = _run(r, reg, y0, 2.0, valve=0.0, xd=xd)
    got = (sp.tsat_mid(y[r.i_p]) - sp.tsat_mid(y0[r.i_p])) / 2.0
    want = -10e6 / r.p.c_shell
    print(f"dT/dt {got:.4f} K/s, Q/C {want:.4f} K/s")
    assert got == pytest.approx(want, rel=0.01)


def test_leak_flows_only_towards_the_lower_pressure():
    r, reg = make()
    y, _ = steady(r, reg, 10e6)
    f = flows(r, y, leak_design=0.5)
    y[r.valve.i_x] = 0.0
    g = flows(r, y, leak_design=0.5)
    print(f"leak {f.m_leak:.3f} kg/s at full duty, {g.m_leak:.3f} with the supply shut")
    assert f.m_leak == pytest.approx(0.5, rel=1e-6)
    assert g.m_leak == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("key,value", [
    ("enabled", 1), ("q_design", 0.0), ("ua", -1.0), ("p_tube_max", 2.5e6),
    ("p_heat_min", 0.05e6), ("p_heat", 1.8e6), ("c_shell", math.nan),
    ("t_coldest", 290.0), ("level_flood", 1.5)])
def test_bad_parameters_are_refused(key, value):
    with pytest.raises(ValueError, match="reboiler"):
        params() if key == "enabled" and value is True else ReboilerParams.from_config(
            {**params().__dict__, key: value})
    print(f"reboiler.{key} = {value!r} refused")


def test_unknown_and_missing_keys_are_refused():
    d = dict(params().__dict__)
    with pytest.raises(TypeError):
        ReboilerParams.from_config({**d, "tubes": 3})
    d.pop("ua")
    with pytest.raises(TypeError):
        ReboilerParams.from_config(d)
