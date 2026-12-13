"""Manual -> auto on the hotwell makeup and spill loops keeps their opening point.

Both loops use "conditional" anti-windup and normally sit shut inside the
hotwell band. Manual mode tracks the integrator, I = u - kp*e, so that a
return to auto is bumpless. With the valve held shut by hand and the level
well inside the band that put I = -kp*e, the anti-windup then froze it, and
the valve's opening point moved from the setpoint to wherever the level was
at the moment of the return.

Rule under test: while in manual with the output AT a limit, I = 0 whenever
the proportional term alone holds the output at that limit; otherwise the
bumpless tracking is unchanged.

Every test prints what it measured.
"""
import pytest

from hotwell.control.pid import PI, PIParams
from hotwell.plant import load_config
from hotwell.simulator import Simulator

DT = 0.05
MAKEUP = dict(kp=13.0, ki=0.044, sp=-0.45)     # opens BELOW its setpoint
SPILL = dict(kp=-13.0, ki=-0.044, sp=0.45)     # opens ABOVE its setpoint


def _pi(kp, ki, sp, aw="conditional") -> PI:
    return PI(PIParams(kp=kp, ki=ki, lo=0.0, hi=1.0, t_track=15.0, anti_windup=aw), sp)


def _manual(pi: PI, cmd: float, pv: float, steps: int = 200) -> None:
    pi.mode, pi.manual_cmd = "manual", cmd
    for _ in range(steps):
        pi.update(pv, DT)
    pi.mode = "auto"


def _opening_pv(pi: PI, pv0: float, direction: float) -> float:
    """Walk pv from pv0 in 1 mm steps (one controller step each) until the
    output leaves zero; returns that pv."""
    pv = pv0
    for _ in range(2000):
        if pi.update(pv, DT) > 0.0:
            return pv
        pv += direction * 1.0e-3
    raise AssertionError("valve never opened")


# ----------------------------------------------------------------- PI in isolation

@pytest.mark.parametrize("name,loop,pv_band,direction", [
    ("makeup", MAKEUP, 0.14, -1.0),
    ("spill", SPILL, 0.14, +1.0),
])
def test_shut_by_hand_inside_the_band_then_auto_opens_at_the_setpoint(name, loop, pv_band, direction):
    pi = _pi(**loop)
    _manual(pi, 0.0, pv_band)
    i_ret = pi.integ
    u_first = pi.update(pv_band, DT)
    pv_open = _opening_pv(pi, pv_band, direction)
    print(f"\n{name}: 10 s in manual at 0 with level {pv_band:+.2f} m; back in auto I {i_ret}; "
          f"first auto output {u_first}; valve first opens at level {pv_open:+.4f} m "
          f"(setpoint {loop['sp']:+.2f})")
    assert i_ret == 0.0
    assert u_first == 0.0
    assert abs(pv_open - loop["sp"]) <= 1.5e-3      # the first 1 mm step past the setpoint


@pytest.mark.parametrize("name,loop,pv", [
    ("makeup", MAKEUP, -0.60),     # level BELOW the makeup setpoint: auto wants it open
    ("spill", SPILL, 0.60),        # level ABOVE the spill setpoint: auto wants it open
])
def test_shut_by_hand_where_auto_wants_it_open_stays_bumpless(name, loop, pv):
    pi = _pi(**loop)
    _manual(pi, 0.0, pv)
    e = loop["sp"] - pv
    i_ret = pi.integ
    u_first = pi.update(pv, DT)
    print(f"\n{name}: manual at 0 with level {pv:+.2f} m (kp*e = {loop['kp'] * e:+.3f}); "
          f"back in auto I {i_ret:+.4f} (tracking value {-loop['kp'] * e:+.4f}); "
          f"first auto output {u_first:.6f}")
    assert i_ret == pytest.approx(-loop["kp"] * e, abs=1e-12)
    # one integration step away from the manual output of 0
    assert 0.0 <= u_first <= abs(loop["ki"] * e) * DT + 1e-12


@pytest.mark.parametrize("name,loop,pv", [
    ("makeup", MAKEUP, -0.60),     # kp*e = +1.95 >= hi
    ("spill", SPILL, 0.60),
])
def test_held_wide_open_by_hand_where_p_alone_saturates_returns_with_zero_integrator(name, loop, pv):
    pi = _pi(**loop)
    _manual(pi, 1.0, pv)
    i_ret = pi.integ
    u_first = pi.update(pv, DT)
    print(f"\n{name}: manual at 1 with level {pv:+.2f} m (kp*e = {loop['kp'] * (loop['sp'] - pv):+.3f}); "
          f"back in auto I {i_ret}; first auto output {u_first}")
    assert i_ret == 0.0
    assert u_first == 1.0


@pytest.mark.parametrize("name,loop", [("makeup", MAKEUP), ("spill", SPILL)])
def test_mid_range_manual_output_still_tracks(name, loop):
    """Not at a limit: the bumpless tracking is untouched (I = u - kp*e)."""
    pi = _pi(**loop)
    pv = 0.14
    _manual(pi, 0.5, pv)
    e = loop["sp"] - pv
    i_ret = pi.integ
    u_first = pi.update(pv, DT)
    print(f"\n{name}: manual at 0.5 with level {pv:+.2f} m; back in auto I {i_ret:+.4f} "
          f"(0.5 - kp*e = {0.5 - loop['kp'] * e:+.4f}); first auto output {u_first:.6f}")
    assert i_ret == pytest.approx(0.5 - loop["kp"] * e, abs=1e-12)
    assert abs(u_first - 0.5) <= abs(loop["ki"] * e) * DT + 1e-12


def test_backcalc_loops_keep_plain_tracking_at_a_limit():
    """The rule is for "conditional" loops only; the other loops are unchanged."""
    pi = _pi(aw="backcalc", **MAKEUP)
    _manual(pi, 0.0, 0.14)
    e = MAKEUP["sp"] - 0.14
    print(f"\nbackcalc: manual at 0 with level +0.14 m; I {pi.integ:+.4f} "
          f"(tracking value {-MAKEUP['kp'] * e:+.4f})")
    assert pi.integ == pytest.approx(-MAKEUP["kp"] * e, abs=1e-12)


# ----------------------------------------------------------------- whole plant

def _sim(load_mw: float = 60.0) -> Simulator:
    sim = Simulator(load_config(), seed=0)
    sim.initialize_steady_state(load_mw)
    return sim


@pytest.mark.parametrize("loop,cmd_key,attr", [
    ("hotwell_level", "makeup_valve.manual_cmd", "mu_x"),
    ("hotwell_spill", "spill_valve.manual_cmd", "spill_x"),
])
def test_plant_ten_seconds_in_manual_shut_leaves_the_opening_point_alone(loop, cmd_key, attr):
    sim = _sim()
    pi = sim.control.loop(loop)
    sim.step({f"loop.{loop}.mode": "manual", cmd_key: 0.0})
    for _ in range(199):
        sim.step()
    sim.step({f"loop.{loop}.mode": "auto"})
    opens_at = pi.sp + pi.integ / pi.p.kp
    print(f"\n{loop}: t {sim.t:.2f} s back in auto at level {sim.last_aux.hw_level_rel:+.4f} m; "
          f"I {pi.integ}; valve command {getattr(sim.commands, attr)}; "
          f"opening point {opens_at:+.4f} m (setpoint {pi.sp:+.2f})")
    assert pi.integ == 0.0
    assert getattr(sim.commands, attr) == 0.0


def test_plant_load_drop_after_a_manual_spell_admits_no_makeup():
    """The symptom: with the opening point moved up to the starting level, the
    first load reduction (hotwell falls as the drum circuit takes up water)
    opened the makeup valve inside the band."""
    sim = _sim(66.0)
    sim.step({"loop.hotwell_level.mode": "manual", "makeup_valve.manual_cmd": 0.0})
    for _ in range(199):
        sim.step()
    sim.step({"loop.hotwell_level.mode": "auto"})
    nv0 = sim.plant.loads.nonvital.p0
    sim.load_driver.set_load("nonvital", nv0 - 30.0e6, 300.0)
    lo = sim.last_aux.hw_level_rel
    mu_max = 0.0
    while sim.t < 1200.0 - 0.5 * sim.dt:
        sim.step()
        lo = min(lo, sim.last_aux.hw_level_rel)
        mu_max = max(mu_max, sim.commands.mu_x)
    pi = sim.control.hotwell_level
    print(f"\n66 -> 36 MW after 10 s of manual-shut makeup: hotwell minimum {lo * 1e3:+.0f} mm "
          f"(makeup setpoint {pi.sp * 1e3:+.0f} mm); max makeup command {mu_max}; "
          f"makeup admitted {sim.audit_acc.makeup_kg:.1f} kg; dead {sim.disc.plant_dead}")
    assert not sim.disc.plant_dead
    assert lo > pi.sp
    assert mu_max == 0.0
    assert sim.audit_acc.makeup_kg == 0.0
