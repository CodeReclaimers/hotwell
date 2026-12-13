"""Hotwell spill (dump) valve: condensate-pump discharge -> storage tank.

The other half of the hotwell inventory control: the makeup valve (M5b) admits
water when the hotwell falls below -0.30 m; the spill valve removes it when the
hotwell rises above +0.30 m. Reverse-acting PI (negative gains) with
conditional anti-windup; direct valve (no actuator lag); closed with I = 0 at
initialisation. Gates:

(a) closed in normal operation (60 MW hold; slow: the 66-36-66 MW cycle);
(b) overfill by ~5 t of manual makeup: the spill opens, the hotwell settles at
    the spill setpoint, the surplus leaves, mass and energy audits close;
(c) manual mode: wide-open capacity at the design condition; bumpless return;
(d) no condensate pump running -> no spill flow whatever the command;
(e) the anti-windup generalisation: positive-gain loops unchanged bit for bit,
    and the negative-gain loop does not wind up while it sits closed;
(f) both drum models, economizer off/on, for (a) and (b).

Every test prints what it measured.
"""
from dataclasses import replace

import numpy as np
import pytest
from test_golden_hashes import FIDELITIES

from hotwell.control.pid import PI, PIParams
from hotwell.plant import load_config
from hotwell.simulator import Simulator

VARIANTS = [(f, e) for f in sorted(FIDELITIES) for e in (False, True)]
BASE = ("two_state_1e", False)


def _cfg(fidelity: str = "two_state_1e", eco: bool = False) -> dict:
    cfg = load_config()
    model, three_element = FIDELITIES[fidelity]
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    cfg["economizer"]["enabled"] = eco
    return cfg


def _sim(fidelity: str = "two_state_1e", eco: bool = False, load_mw: float = 60.0) -> Simulator:
    sim = Simulator(_cfg(fidelity, eco), seed=0)
    sim.initialize_steady_state(load_mw)
    return sim


def _variants(slow_all_but_base: bool):
    out = []
    for v in VARIANTS:
        marks = [pytest.mark.slow] if (slow_all_but_base and v != BASE) else []
        out.append(pytest.param(*v, marks=marks, id=f"{v[0]}-eco{int(v[1])}"))
    return out


# ------------------------------------------------------------ (a) normal operation

def test_spill_loop_starts_closed_with_zero_integrator():
    sim = _sim()
    pi = sim.control.hotwell_spill
    cfg = sim.cfg["control"]["hotwell_spill"]
    print(f"\nspill loop at init: sp {pi.sp:+.3f} m, kp {pi.p.kp}, ki {pi.p.ki}, "
          f"I {pi.integ}, output {pi.output}, cmd {sim.commands.spill_x}; "
          f"hotwell {sim.last_aux.hw_level_rel:+.4f} m; spill flow {sim.last_aux.m_spill}")
    assert pi.sp == cfg["setpoint"] == 0.30
    assert pi.p.kp < 0.0 and pi.p.ki < 0.0
    assert pi.p.anti_windup == "conditional"
    assert pi.integ == 0.0 and pi.output == 0.0
    assert sim.commands.spill_x == 0.0
    assert sim.last_aux.m_spill == 0.0
    assert sim.last_obs.values["spill_flow"] == 0.0
    assert sim.last_obs.values["spill_valve_pos"] == 0.0


@pytest.mark.parametrize("fidelity,eco", _variants(slow_all_but_base=False))
def test_hold_at_60_mw_never_commands_the_spill_valve(fidelity, eco):
    sim = _sim(fidelity, eco)
    cmd_max = flow_max = 0.0
    lo = hi = sim.last_aux.hw_level_rel
    while sim.t < 600.0 - 0.5 * sim.dt:
        sim.step()
        cmd_max = max(cmd_max, sim.commands.spill_x)
        flow_max = max(flow_max, sim.last_aux.m_spill)
        lo, hi = min(lo, sim.last_aux.hw_level_rel), max(hi, sim.last_aux.hw_level_rel)
    print(f"\n{fidelity} eco={eco}: 600 s at 60 MW, hotwell {lo:+.4f}..{hi:+.4f} m; "
          f"max spill cmd {cmd_max}; max spill flow {flow_max}; "
          f"I {sim.control.hotwell_spill.integ}")
    assert cmd_max == 0.0 and flow_max == 0.0
    assert sim.control.hotwell_spill.integ == 0.0


@pytest.mark.slow
@pytest.mark.parametrize("fidelity,eco", VARIANTS)
def test_load_cycle_never_commands_the_spill_valve(fidelity, eco):
    """66 -> 36 -> 66 MW, 5-minute ramps, 40-minute holds (tests/test_hotwell_band.py)."""
    sim = _sim(fidelity, eco, 66.0)
    nv0 = sim.plant.loads.nonvital.p0
    plan = [(300.0, nv0 - 30.0e6), (3000.0, nv0)]
    lo = hi = sim.last_aux.hw_level_rel
    cmd_max = flow_max = 0.0
    while sim.t < 5700.0 - 0.5 * sim.dt:
        if plan and sim.t >= plan[0][0] - 1e-9:
            sim.load_driver.set_load("nonvital", plan.pop(0)[1], 300.0)
        sim.step()
        lo, hi = min(lo, sim.last_aux.hw_level_rel), max(hi, sim.last_aux.hw_level_rel)
        cmd_max = max(cmd_max, sim.commands.spill_x)
        flow_max = max(flow_max, sim.last_aux.m_spill)
    print(f"\n{fidelity} eco={eco}: hotwell {lo * 1e3:+.0f}..{hi * 1e3:+.0f} mm; "
          f"max spill cmd {cmd_max}; max spill flow {flow_max}; dead {sim.disc.plant_dead}")
    assert not sim.disc.plant_dead
    assert cmd_max == 0.0 and flow_max == 0.0


# ------------------------------------------------------------ (b) overfill

SURPLUS_KG = 5000.0     # 0.31 m of level on 16 m2: to about +0.39 m with no spill


def _overfill(fidelity: str, eco: bool, t_end: float = 3600.0):
    """Makeup to manual at 10 s, wide open until SURPLUS_KG admitted, then closed
    and back to auto. Returns the simulator and a per-step record."""
    sim = _sim(fidelity, eco)
    rec = []
    phase = 0
    t_mu_closed = t_open = None
    hi_active_last = None
    while sim.t < t_end - 0.5 * sim.dt:
        act = None
        if phase == 0 and sim.t >= 10.0 - 1e-9:
            act, phase = {"loop.hotwell_level.mode": "manual",
                          "makeup_valve.manual_cmd": 1.0}, 1
        elif phase == 1 and sim.audit_acc.makeup_kg >= SURPLUS_KG:
            act, phase = {"makeup_valve.manual_cmd": 0.0}, 2
        elif phase == 2:
            act, phase, t_mu_closed = {"loop.hotwell_level.mode": "auto"}, 3, sim.t
        obs = sim.step(act)
        a = sim.last_aux
        if t_open is None and sim.commands.spill_x > 0.0:
            t_open = sim.t
        if ("HOTWELL_HI", "active") in obs.alarms:
            hi_active_last = sim.t
        rec.append((sim.t, a.hw_level_rel, obs.values["hotwell_level"], a.m_spill,
                    a.m_makeup, sim.commands.spill_x, sim.audit().energy_residual_frac))
    return sim, np.array(rec), t_open, t_mu_closed, hi_active_last


@pytest.mark.parametrize("fidelity,eco", _variants(slow_all_but_base=True))
def test_overfill_spills_the_surplus_and_settles_at_the_setpoint(fidelity, eco):
    sim, r, t_open, t_mu_closed, hi_last = _overfill(fidelity, eco)
    t, lvl, lvl_s, m_sp, m_mu, x_sp, eres = r.T
    sp = sim.cfg["control"]["hotwell_spill"]["setpoint"]
    h0 = sim.cfg["condenser"]["hw_level_init"]
    rep = sim.audit()
    settled = t >= t[-1] - 600.0          # last 10 minutes
    lvl_mean = float(lvl[settled].mean())
    # surplus: everything admitted minus what raises the hotwell from its
    # starting level to the settled level (hotwell density at the final p_cond)
    from hotwell import steam_properties as sp_
    rho = sp_.rho_f_t(sp_.tsat_lowp(sim.last_aux.p_cond))
    fill = rho * sim.plant.condenser.p.a_hotwell * (lvl_mean - h0)
    surplus = rep.mass_makeup_integrated - fill
    after = t > t_mu_closed
    mu_after = float(np.sum(0.5 * (m_mu[after][1:] + m_mu[after][:-1])) * sim.dt)
    print(f"\n{fidelity} eco={eco}: makeup closed at {t_mu_closed:.2f} s "
          f"({rep.mass_makeup_integrated:.1f} kg admitted in all, {mu_after:.1f} kg after "
          f"return to auto); spill first commanded at {t_open:.2f} s; peak level "
          f"{lvl.max():+.4f} m at {t[lvl.argmax()]:.1f} s; HOTWELL_HI last active "
          f"{hi_last}; max spill flow {m_sp.max():.3f} kg/s")
    print(f"  settled (last 600 s): level mean {lvl_mean:+.5f} m (sp {sp:+.2f}; "
          f"error {(lvl_mean - sp) * 1e3:+.2f} mm), range {lvl[settled].min():+.4f}.."
          f"{lvl[settled].max():+.4f} m; spill flow mean {m_sp[settled].mean():.4f} kg/s; "
          f"makeup flow mean {m_mu[settled].mean():.4f} kg/s")
    print(f"  spilled {rep.mass_spill_integrated:.1f} kg vs surplus {surplus:.1f} kg "
          f"(diff {rep.mass_spill_integrated - surplus:+.1f} kg); mass drift "
          f"{rep.mass_drift_frac:.3e}; energy residual mean over the settled window "
          f"{eres[settled].mean():+.3e} (range {eres[settled].min():+.2e}.."
          f"{eres[settled].max():+.2e}); dead {sim.disc.plant_dead}")
    assert not sim.disc.plant_dead and sim.envelope_exit is None
    assert t_open is not None and t_open < t_mu_closed + 60.0
    # the spill valve took the level back down: no standing HOTWELL_HI
    assert ("HOTWELL_HI", "active") not in sim.last_obs.alarms
    assert hi_last is None or hi_last < t[-1] - 1200.0
    # Measured 2026-12-13 with the 16 m2 hotwell: -9.1 .. -9.8 mm over the four
    # variants (-7.5 .. -8.8 mm at 8 m2 with a 3 t surplus). The loop
    # closes BELOW its setpoint: the integrator is frozen at the value it held
    # when the output reached 0, and the level stops at sp - I/|kp|.
    assert abs(lvl_mean - sp) < 0.01
    assert rep.mass_spill_integrated == pytest.approx(surplus, rel=0.02)
    assert abs(rep.mass_drift_frac) < 1e-6
    assert abs(eres[settled].mean()) < 1e-3


# ------------------------------------------------------------ (c) manual mode

def test_manual_wide_open_passes_capacity_design_at_the_design_condition():
    sim = _sim()
    sim.step({"loop.hotwell_spill.mode": "manual", "spill_valve.manual_cmd": 1.0})
    sim.step()
    a = sim.last_aux
    pl = sim.plant
    cap = sim.cfg["spill"]["capacity_design"]
    # flow predicted from the same formula with this step's values
    from hotwell import steam_properties as sp_
    from hotwell.components.pumps import G
    rho = sp_.rho_f_t(sp_.tsat_lowp(a.p_cond))
    hw_abs = a.hw_level_rel + pl.condenser.p.hw_level_nominal
    p_dis = a.p_cond + rho * G * (pl.z_hw + hw_abs) + rho * G * a.cond_flow.head
    dp = p_dis - (pl.mu_p_atm + pl.mu_head)
    pred = pl.cv_spill * np.sqrt(dp)
    print(f"\nwide-open spill {a.m_spill:.5f} kg/s (capacity_design {cap}); "
          f"rel err {(a.m_spill - cap) / cap:+.3e}; hotwell {a.hw_level_rel:+.4f} m, "
          f"p_cond {a.p_cond:.1f} Pa, CP head {a.cond_flow.head:.3f} m, dp {dp / 1e3:.2f} kPa; "
          f"formula {pred:.5f}; sensed {sim.last_obs.values['spill_flow']} kg/s, "
          f"pos {sim.last_obs.values['spill_valve_pos']}")
    assert a.m_spill == pytest.approx(pred, rel=1e-12)
    assert a.m_spill == pytest.approx(cap, rel=0.01)
    assert sim.commands.spill_x == 1.0
    assert sim.last_obs.values["spill_valve_pos"] == 1.0


def test_manual_command_rejected_in_auto():
    sim = _sim()
    sim.step({"spill_valve.manual_cmd": 0.5})
    print(f"\nrejected: {[r.reason for r in sim.rejected]}; cmd {sim.commands.spill_x}")
    assert any("hotwell_spill loop in auto" in r.reason for r in sim.rejected)
    assert sim.commands.spill_x == 0.0


def test_return_to_auto_is_bumpless():
    sim = _sim()
    sim.step({"loop.hotwell_spill.mode": "manual", "spill_valve.manual_cmd": 0.5})
    for _ in range(199):
        sim.step()
    u_man = sim.commands.spill_x
    pv_man = sim.last_obs.values["hotwell_level"]
    sim.step({"loop.hotwell_spill.mode": "auto"})
    u_auto = sim.commands.spill_x
    pv_auto = sim.last_obs.values["hotwell_level"]
    pi = sim.control.hotwell_spill
    print(f"\nlast manual output {u_man} (pv {pv_man:+.4f}); first auto output {u_auto:.6f} "
          f"(pv {pv_auto:+.4f}); jump {u_auto - u_man:+.3e}; I {pi.integ:.4f}; "
          f"spill flow {sim.last_aux.m_spill:.3f} kg/s")
    assert u_man == 0.5
    # one step of pv change through kp plus one integration step: |kp|*1 mm LSB
    assert abs(u_auto - u_man) <= abs(pi.p.kp) * 1.0e-3 + abs(pi.p.ki) * 0.5 * sim.dt + 1e-12


# ------------------------------------------------------------ (d) no pump running

def test_no_condensate_pump_running_no_spill_flow():
    sim = _sim()
    pl = sim.plant
    # algebraic check: both CP speeds zero, valve commanded wide open
    y = sim.y.copy()
    y[pl.pumps["cp1"].i_s] = 0.0
    y[pl.pumps["cp2"].i_s] = 0.0
    cmds = replace(sim.commands, spill_x=1.0)
    _, a = pl.deriv(y, cmds, sim.disc)
    print(f"\nCP speeds 0, spill cmd 1.0: spill flow {a.m_spill}; condensate flow {a.m_cond}; "
          f"CP head {a.cond_flow.head}")
    assert a.m_spill == 0.0
    # dynamic: stop CP-1 with the spill valve wide open in manual
    sim.step({"loop.hotwell_spill.mode": "manual", "spill_valve.manual_cmd": 1.0})
    sim.step({"cp1.stop": True})
    t_stop = sim.t
    t_zero = None
    while sim.t < t_stop + 30.0:
        sim.step()
        if t_zero is None and sim.last_aux.m_spill == 0.0:
            t_zero = sim.t
    s1 = sim.y[pl.pumps["cp1"].i_s]
    print(f"CP-1 stopped at {t_stop:.2f} s with spill wide open: spill flow zero from "
          f"{t_zero} s ({t_zero - t_stop:.2f} s of coast-down); at {sim.t:.1f} s CP-1 speed "
          f"{s1:.2e}, spill flow {sim.last_aux.m_spill}, cmd {sim.commands.spill_x}")
    assert t_zero is not None
    assert sim.last_aux.m_spill == 0.0 and sim.commands.spill_x == 1.0


# ------------------------------------------------------------ (e) the PI change

def _old_update(pi: PI, pv: float, dt: float) -> float:
    """PI.update as it was before the spill valve (be95c1d), verbatim."""
    e = pi.sp - pv
    if pi.mode == "manual":
        u = pi.manual_cmd
        if u < pi.p.lo:
            u = pi.p.lo
        elif u > pi.p.hi:
            u = pi.p.hi
        pi.integ = u - pi.p.kp * e
        pi.output = u
        return u
    u_raw = pi.p.kp * e + pi.integ
    u = u_raw
    if u < pi.p.lo:
        u = pi.p.lo
    elif u > pi.p.hi:
        u = pi.p.hi
    if pi.p.anti_windup == "conditional":
        if not ((u_raw <= pi.p.lo and e < 0.0) or (u_raw >= pi.p.hi and e > 0.0)):
            pi.integ += pi.p.ki * e * dt
    else:
        pi.integ += (pi.p.ki * e + (u - u_raw) / pi.p.t_track) * dt
    pi.output = u
    return u


@pytest.mark.parametrize("aw", ["conditional", "backcalc"])
@pytest.mark.parametrize("gains", [(13.0, 0.044), (3.0, 0.05), (0.0, 0.0)],
                         ids=["makeup", "drum_level", "stub"])
def test_positive_gain_loops_are_bit_identical_to_the_old_formula(aw, gains):
    rng = np.random.default_rng(20261213)
    n = 40000
    # a recorded input: slow wander through both limits plus 1 mm noise, with
    # manual segments, exact zeros of the error and exact limit hits
    pv = -0.45 + 0.6 * np.sin(np.arange(n) * 2e-4) + rng.normal(0.0, 1e-3, n)
    pv[1000:1100] = -0.45
    mode = np.where((np.arange(n) // 5000) % 4 == 3, "manual", "auto")
    if aw == "conditional":
        # Manual tracking on a conditional loop changed after this test was
        # written (I = 0 at a limit the proportional term holds; see
        # test_hotwell_auto_return.py), so the old formula is the reference
        # in auto only. Back-calculation loops keep the manual segments.
        mode = np.full(n, "auto")
    man = rng.uniform(-0.2, 1.2, n)
    kp, ki = gains
    params = PIParams(kp=kp, ki=ki, lo=0.0, hi=1.0, t_track=15.0, anti_windup=aw)
    new, old = PI(params, -0.45), PI(params, -0.45)
    out_new, out_old = np.empty(n), np.empty(n)
    i_new, i_old = np.empty(n), np.empty(n)
    for k in range(n):
        for pi in (new, old):
            pi.mode, pi.manual_cmd = str(mode[k]), float(man[k])
        out_new[k] = new.update(float(pv[k]), 0.05)
        out_old[k] = _old_update(old, float(pv[k]), 0.05)
        i_new[k], i_old[k] = new.integ, old.integ
    n_sat = int(np.sum((out_new == 0.0) | (out_new == 1.0)))
    print(f"\n{aw} kp {kp} ki {ki}: {n} steps ({n_sat} at a limit); outputs identical "
          f"{np.array_equal(out_new, out_old)}, integrators identical "
          f"{np.array_equal(i_new, i_old)}; output bytes equal "
          f"{out_new.tobytes() == out_old.tobytes()}")
    assert out_new.tobytes() == out_old.tobytes()
    assert i_new.tobytes() == i_old.tobytes()


def test_negative_gain_loop_does_not_wind_up_while_closed():
    """Four hours closed with the level 0.23 m BELOW the spill setpoint, then the
    level crosses it: the valve opens on the first step. The pre-spill
    conditional rule (freeze only for e < 0 at lo) would have integrated
    ki*e*t = -0.088*0.23*14400 s and kept the valve shut for a long time."""
    cfg = load_config()["control"]["hotwell_spill"]
    params = PIParams(kp=cfg["kp"], ki=cfg["ki"], lo=cfg["lo"], hi=cfg["hi"],
                      t_track=cfg["t_track"], anti_windup=cfg["anti_windup"])
    new, old = PI(params, cfg["setpoint"]), PI(params, cfg["setpoint"])
    dt, n = 0.05, int(4 * 3600 / 0.05)
    for _ in range(n):
        new.update(0.07, dt)
        _old_update(old, 0.07, dt)
    pv_cross = cfg["setpoint"] + 0.01
    u_new = new.update(pv_cross, dt)
    u_old = _old_update(old, pv_cross, dt)
    # how long the old rule would keep the valve shut with the level held 10 mm
    # high: u_raw = kp*e + I reaches 0 after -(kp*e + I)/(ki*e) seconds
    e = cfg["setpoint"] - pv_cross
    t_shut = -(cfg["kp"] * e + old.integ) / (cfg["ki"] * e)
    print(f"\nafter 4 h at +0.07 m (sp {cfg['setpoint']:+.2f}): new I {new.integ}, "
          f"old-rule I {old.integ:.2f}")
    print(f"level steps to {pv_cross:+.2f} m: new output {u_new:.4f} on the first step "
          f"(kp*e = {-cfg['kp'] * 0.01:.4f}); old rule {u_old}, shut for another "
          f"{t_shut:.0f} s with the level held there")
    assert new.integ == pytest.approx(cfg["ki"] * (-0.01) * dt)
    assert u_new == pytest.approx(-cfg["kp"] * 0.01, rel=1e-12)
    assert u_new > 0.0
    assert u_old == 0.0


def test_negative_gain_loop_freezes_at_hi_while_level_keeps_rising():
    """The mirror case: saturated wide open with the level above setpoint, the
    integrator must not keep growing (it would hold the valve open late)."""
    p = PIParams(kp=-13.0, ki=-0.044, lo=0.0, hi=1.0, t_track=15.0, anti_windup="conditional")
    pi = PI(p, 0.45)
    for _ in range(20000):
        pi.update(0.60, 0.05)           # kp*e = 1.95: saturated at hi
    i_sat = pi.integ
    u = pi.update(0.46, 0.05)
    print(f"\n1000 s at +0.60 m (saturated open): I {i_sat}; level back to +0.46 m -> "
          f"output {u:.4f}")
    assert i_sat == 0.0
    assert u == pytest.approx(0.13, rel=1e-12)


# ------------------------------------------------------------ contract (append-only)

def test_spill_contract_is_appended():
    """The two instruments come after every existing one, their noise streams
    after every existing sensor stream, and the two actions exist."""
    from hotwell.actions import ACTION_SCHEMA
    from hotwell.rng import STREAM_IDS
    from hotwell.sensors import OBSERVATION_SPEC
    from hotwell.units import INSTRUMENT_UNITS
    names = [s.name for s in OBSERVATION_SPEC]
    keys = [a.key for a in ACTION_SCHEMA]
    print(f"\n{len(names)} instruments, last four {names[-4:]}; spill streams "
          f"{STREAM_IDS['sensor.spill_flow']}, {STREAM_IDS['sensor.spill_valve_pos']}; "
          f"{len(keys)} actions")
    assert names[-2:] == ["spill_flow", "spill_valve_pos"]
    assert names[:-2][-4:] == ["makeup_flow", "makeup_valve_pos",
                               "cp1_npsh_margin", "cp2_npsh_margin"]
    assert STREAM_IDS["sensor.spill_flow"] == 1026
    assert STREAM_IDS["sensor.spill_valve_pos"] == 1027
    assert max(v for k, v in STREAM_IDS.items()
               if k.startswith("sensor.") and "spill" not in k) == 1025
    assert {"spill_flow", "spill_valve_pos"} <= set(INSTRUMENT_UNITS)
    assert {"loop.hotwell_spill.mode", "spill_valve.manual_cmd"} <= set(keys)
