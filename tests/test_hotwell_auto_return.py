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
MAKEUP = dict(kp=26.0, ki=0.088, sp=-0.30)     # opens BELOW its setpoint
SPILL = dict(kp=-26.0, ki=-0.088, sp=0.30)     # opens ABOVE its setpoint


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
    ("makeup", MAKEUP, 0.07, -1.0),
    ("spill", SPILL, 0.07, +1.0),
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
    ("makeup", MAKEUP, -0.60),     # kp*e = +7.8 >= hi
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
    pv = 0.07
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
    _manual(pi, 0.0, 0.07)
    e = MAKEUP["sp"] - 0.07
    print(f"\nbackcalc: manual at 0 with level +0.07 m; I {pi.integ:+.4f} "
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


# ------------------------------------------------- shut in auto: integrator reset
#
# The two cases the manual rule above cannot reach. Rule under test: in auto,
# while a "conditional" loop's output is clamped at lo and the error drives it
# further in, I = 0 (it was: I frozen at whatever it held when the valve shut).

@pytest.mark.parametrize("name,loop,direction", [
    ("makeup", MAKEUP, -1.0),
    ("spill", SPILL, +1.0),
])
def test_part_open_by_hand_then_auto_is_bumpless_and_ends_with_the_opening_point_at_the_setpoint(
        name, loop, direction):
    pi = _pi(**loop)
    pv = 0.07
    _manual(pi, 0.5, pv)
    u_first = pi.update(pv, DT)
    n_shut = None
    for k in range(20000):                 # level held: the loop winds the valve shut
        if pi.update(pv, DT) == 0.0:
            n_shut = k + 2
            break
    i_shut = pi.integ
    pv_open = _opening_pv(pi, pv, direction)
    print(f"\n{name}: manual at 0.5 with level {pv:+.2f} m; first auto output {u_first:.6f}; "
          f"shut after {n_shut * DT:.1f} s in auto; I once shut {i_shut}; "
          f"valve next opens at level {pv_open:+.4f} m (setpoint {loop['sp']:+.2f})")
    assert abs(u_first - 0.5) <= abs(loop["ki"] * (loop["sp"] - pv)) * DT + 1e-12
    assert n_shut is not None
    assert i_shut == 0.0
    assert abs(pv_open - loop["sp"]) <= 1.5e-3


@pytest.mark.parametrize("name,loop,direction", [
    ("makeup", MAKEUP, -1.0),
    ("spill", SPILL, +1.0),
])
def test_after_regulating_in_auto_the_valve_reopens_at_the_setpoint(name, loop, direction):
    """Ordinary auto: 200 s with the level 5 mm on the open side (the integrator
    builds), then the level goes back into the band and the valve shuts."""
    pi = _pi(**loop)
    pv_reg = loop["sp"] + direction * 5.0e-3
    for _ in range(4000):
        pi.update(pv_reg, DT)
    i_reg, u_reg = pi.integ, pi.output
    pv_band = loop["sp"] - direction * 0.10
    u_band = pi.update(pv_band, DT)
    i_shut = pi.integ
    pv_open = _opening_pv(pi, pv_band, direction)
    print(f"\n{name}: 200 s at {pv_reg:+.3f} m: output {u_reg:.4f}, I {i_reg:.4f}; level to "
          f"{pv_band:+.2f} m: output {u_band}, I {i_shut}; valve next opens at "
          f"{pv_open:+.4f} m (setpoint {loop['sp']:+.2f}; frozen I would give "
          f"{loop['sp'] + i_reg / loop['kp']:+.4f})")
    assert i_reg > 0.03 and u_reg > 0.0
    assert u_band == 0.0
    assert i_shut == 0.0
    assert abs(pv_open - loop["sp"]) <= 1.5e-3


def test_integrator_still_runs_while_shut_with_the_error_asking_to_open():
    """Shut, but the level is on the OPEN side of the setpoint (a large negative
    integrator from tracking): no reset, the integrator works its way back."""
    pi = _pi(**MAKEUP)
    _manual(pi, 0.0, -0.60)                # I = -kp*e = -7.8
    i0 = pi.integ
    for _ in range(200):
        pi.update(-0.60, DT)
    print(f"\nmakeup shut at level -0.60 m: I {i0:+.4f} -> {pi.integ:+.4f} after 10 s "
          f"(ki*e*t = {MAKEUP['ki'] * 0.30 * 10.0:+.4f})")
    assert pi.integ == pytest.approx(i0 + MAKEUP["ki"] * 0.30 * 10.0, abs=1e-9)


def test_plant_spill_part_open_by_hand_then_auto_spills_nothing_once_shut():
    sim = _sim()
    pi = sim.control.hotwell_spill
    sim.step({"loop.hotwell_spill.mode": "manual", "spill_valve.manual_cmd": 0.5})
    for _ in range(199):
        sim.step()
    sim.step({"loop.hotwell_spill.mode": "auto"})
    u_first = sim.commands.spill_x
    t_shut = kg_shut = None
    while sim.t < 3600.0 - 0.5 * sim.dt:
        sim.step()
        if t_shut is None and sim.commands.spill_x == 0.0:
            t_shut, kg_shut = sim.t, sim.audit_acc.spill_kg
    print(f"\nspill 10 s in manual at 0.5, auto at 10.05 s (first auto command {u_first:.4f}); "
          f"shut at {t_shut} s having spilled {kg_shut:.1f} kg; at {sim.t:.0f} s: level "
          f"{sim.last_aux.hw_level_rel:+.4f} m, spilled {sim.audit_acc.spill_kg:.1f} kg, I {pi.integ}, "
          f"opening point {pi.sp + pi.integ / pi.p.kp:+.4f} m")
    assert abs(u_first - 0.5) < 0.05
    assert t_shut is not None and t_shut < 120.0
    assert pi.integ == 0.0
    assert sim.audit_acc.spill_kg == kg_shut
