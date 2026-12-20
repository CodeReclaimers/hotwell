"""Neither the deaerator nor the hotwell can be drawn below empty.

Below the tank bottom the free surface is in the pump suction pipe (flow area
`a_suction`), so suction head falls with every kilogram drawn; the pumps'
cavitation model then collapses the delivered head and the flow stops. A
negative mass state is the water missing from that pipe and cannot go below
-rho * a_suction * z (the pipe drained down to the pump inlet).

The bound is physical: it holds with the suction trips blinded.

Every test prints what it measured.
"""
import pytest

from hotwell.plant import load_config
from hotwell.scenario import Scenario, ScenarioEvent
from hotwell.simulator import Simulator

from test_golden_hashes import FIDELITIES

RHO_C = 992.6   # kg/m3, condensate at about 39 degC (only used for test bounds)


def _sim(fidelity: str, mw: float, events, max_t: float) -> Simulator:
    cfg = load_config()
    model, three_element = FIDELITIES[fidelity]
    cfg["drum"]["model"] = model
    cfg["control"]["drum_level"]["three_element"] = three_element
    sc = Scenario(name="vessel_bounds", seed=1, load_mw=mw, mode="islanded",
                  events=tuple(sorted(events, key=lambda e: e.t)), max_t=max_t)
    sim = Simulator(cfg, scenario=sc)
    sim.initialize_steady_state(mw)
    return sim


def _leg_mass(sim) -> tuple[float, float]:
    """Water held by each suction pipe between tank bottom and pump inlet [kg]."""
    da, co = sim.plant.deaerator, sim.plant.condenser
    return da.rho * da.p.a_suction * da.p.z_da, RHO_C * co.p.a_suction * co.p.z_hw


def _run(sim, until: float) -> dict:
    reg = sim.plant.registry
    i_da, i_hw = reg.index("da.M"), reg.index("hotwell.M")
    out = {"da_min": float("inf"), "hw_min": float("inf"), "hw_max": -float("inf")}
    while sim.t < until - 0.5 * sim.dt:
        obs = sim.step()
        out["da_min"] = min(out["da_min"], sim.y[i_da])
        out["hw_min"] = min(out["hw_min"], sim.y[i_hw])
        out["hw_max"] = max(out["hw_max"], sim.y[i_hw])
        if obs.plant_dead or obs.envelope_exit is not None:
            break
    out["first_out"] = [(round(t, 2), c) for t, c in sim.engine.first_out]
    out["t_end"] = sim.t
    out["dead"] = sim.disc.plant_dead
    return out


def _stuck(*names):
    return [ScenarioEvent(10.0, "sensor_fault", {"target": n, "kind": "stuck"})
            for n in names]


CP1_TRIP = ScenarioEvent(300.0, "trip_pump", {"target": "cp1", "reason": "overload"})
FP_SUCTION = ("fp1_npsh_margin", "fp2_npsh_margin")
ALL_SUCTION = FP_SUCTION + ("cp1_npsh_margin", "cp2_npsh_margin")


# ------------------------------------------------------------- level laws

def test_deaerator_level_continues_into_the_suction_pipe():
    sim = _sim("two_state_1e", 60.0, [], 10.0)
    da = sim.plant.deaerator
    y = list(sim.y)
    leg = da.rho * da.p.a_suction * da.p.z_da
    rows = []
    for m, want in ((da.m_nominal(), da.p.level_nominal),
                    (1.0, 1.0 / (da.rho * da.p.area)),
                    (0.0, 0.0),
                    (-0.5 * leg, -0.5 * da.p.z_da),
                    (-leg, -da.p.z_da),
                    (-3.0 * leg, -da.p.z_da)):
        y[da.i_m] = m
        got = da.level_abs(y)
        rows.append((m, got, want))
        assert got == pytest.approx(want, abs=1e-12)
    print(f"\nDA: a_suction {da.p.a_suction} m2, z_da {da.p.z_da} m, pipe holds {leg:.1f} kg; "
          f"(mass kg, level m, expected m): {[(round(a, 1), round(b, 4), round(c, 4)) for a, b, c in rows]}")


def test_hotwell_level_continues_into_the_suction_pipe():
    sim = _sim("two_state_1e", 60.0, [], 10.0)
    co = sim.plant.condenser
    y = list(sim.y)
    leg = RHO_C * co.p.a_suction * co.p.z_hw
    rows = []
    for m, want in ((co.m_nominal(RHO_C), co.p.hw_level_nominal),
                    (0.0, 0.0),
                    (-0.5 * leg, -0.5 * co.p.z_hw),
                    (-leg, -co.p.z_hw),
                    (-3.0 * leg, -co.p.z_hw)):
        y[co.i_m] = m
        got = co.level_abs(y, RHO_C)
        rows.append((m, got, want))
        assert got == pytest.approx(want, abs=1e-12)
    print(f"\nhotwell: a_suction {co.p.a_suction} m2, z_hw {co.p.z_hw} m, pipe holds {leg:.1f} kg; "
          f"(mass kg, level m, expected m): {[(round(a, 1), round(b, 4), round(c, 4)) for a, b, c in rows]}")


# ------------------------------------------------------------- deaerator

@pytest.mark.parametrize("fidelity", list(FIDELITIES))
@pytest.mark.parametrize("mw", [36.0, 45.0])
def test_part_load_cp_trip_ends_when_the_deaerator_is_empty(fidelity, mw):
    """CP-1 trips at 300 s, nobody acts. At part load the feed pump used to run
    on an empty deaerator indefinitely; now it loses suction and trips."""
    sim = _sim(fidelity, mw, [CP1_TRIP], 1800.0)
    da_leg, hw_leg = _leg_mass(sim)
    r = _run(sim, 1800.0)
    fp = [t for t, c in r["first_out"] if c == "FP1_SUCTION"]
    print(f"\n{fidelity} {mw:.0f} MW: da.M min {r['da_min']:+.1f} kg (pipe holds {da_leg:.1f}); "
          f"hotwell.M max {r['hw_max']:+.1f} kg; end {r['t_end']:.2f} s dead {r['dead']}; "
          f"first_out {r['first_out'][:5]}")
    assert r["da_min"] >= -da_leg
    assert fp and fp[0] - 300.0 < 240.0
    assert r["dead"]


@pytest.mark.parametrize("fidelity", list(FIDELITIES))
def test_deaerator_bound_holds_with_the_suction_trips_blind(fidelity):
    """Same casualty at 45 MW with both feed-pump suction instruments stuck:
    no suction trip can fire, the pumps still cannot draw from an empty pipe."""
    sim = _sim(fidelity, 45.0, _stuck(*FP_SUCTION) + [CP1_TRIP], 1800.0)
    da_leg, _ = _leg_mass(sim)
    r = _run(sim, 1800.0)
    codes = [c for _, c in r["first_out"]]
    print(f"\n{fidelity}: da.M min {r['da_min']:+.1f} kg (pipe holds {da_leg:.1f}); "
          f"end {r['t_end']:.2f} s dead {r['dead']}; first_out {r['first_out'][:5]}")
    assert "FP1_SUCTION" not in codes and "FP2_SUCTION" not in codes
    assert r["da_min"] >= -da_leg
    assert r["dead"]


# ------------------------------------------------------------- hotwell

def _drain_events(leak: float):
    return [ScenarioEvent(5.0, "actuator_stuck", {"target": "makeup_valve"}),
            ScenarioEvent(10.0, "tube_leak", {"m_dot_design": leak})]


def test_hotwell_cannot_be_drawn_below_empty():
    """Makeup stuck shut and a 12 kg/s tube leak at 36 MW drain the hotwell."""
    sim = _sim("two_state_1e", 36.0, _drain_events(12.0), 3600.0)
    da_leg, hw_leg = _leg_mass(sim)
    r = _run(sim, 3600.0)
    print(f"\nhotwell.M min {r['hw_min']:+.1f} kg (pipe holds {hw_leg:.1f}); da.M min "
          f"{r['da_min']:+.1f} kg (pipe holds {da_leg:.1f}); end {r['t_end']:.2f} s dead "
          f"{r['dead']}; first_out {r['first_out'][:5]}")
    assert r["hw_min"] >= -hw_leg
    assert r["da_min"] >= -da_leg
    assert r["first_out"][0][1] == "CP1_SUCTION"
    assert r["dead"]


@pytest.mark.slow
@pytest.mark.parametrize("fidelity", list(FIDELITIES))
@pytest.mark.parametrize("leak", [8.0, 12.0])
@pytest.mark.parametrize("blind", [False, True])
def test_hotwell_drain_bounds(fidelity, leak, blind):
    """The drain casualty across both drum models and two leak sizes, with and
    without all four suction instruments stuck."""
    ev = _drain_events(leak) + (_stuck(*ALL_SUCTION) if blind else [])
    sim = _sim(fidelity, 36.0, ev, 3600.0)
    da_leg, hw_leg = _leg_mass(sim)
    r = _run(sim, 3600.0)
    print(f"\n{fidelity} leak {leak} blind {blind}: hotwell.M min {r['hw_min']:+.1f} kg "
          f"(pipe holds {hw_leg:.1f}); da.M min {r['da_min']:+.1f} kg (pipe holds "
          f"{da_leg:.1f}); end {r['t_end']:.2f} s dead {r['dead']}; first_out {r['first_out'][:5]}")
    assert r["hw_min"] >= -hw_leg
    assert r["da_min"] >= -da_leg
    assert r["dead"]


# ------------------------------------------------------------- reachable alarms

def test_every_protection_set_point_is_inside_its_instrument_range():
    """An instrument clamps at its range ends, and conditions are strict
    (< or >), so a set point at or beyond the end can never be met. DA_HI
    was at the top of the da_level range (+0.5 m) and could not fire."""
    from hotwell.protection.tables import load_protection_table
    from hotwell.sensors import OBSERVATION_SPEC
    spec = {s.name: s for s in OBSERVATION_SPEC}
    bad, n = [], 0
    for row in load_protection_table().conditions:
        s = spec.get(row.signal)
        if s is None:
            continue
        n += 1
        # the reading must be able to pass the set point by at least one count
        ok = (row.setpoint - s.resolution >= s.lo - 1e-12) if row.op == "lt" \
            else (row.setpoint + s.resolution <= s.hi + 1e-12)
        if not ok:
            bad.append((row.id, row.signal, row.op, row.setpoint, (s.lo, s.hi), row.channel))
    print(f"\n{n} protection rows read an instrument; unreachable: {bad}")
    assert n > 10
    assert not bad


def test_da_hi_alarm_fires_on_an_overfilled_deaerator():
    """DA level valve wide open in manual at 36 MW: the deaerator fills from
    the hotwell and DA_HI (da_level > +0.5 m for 5 s) must come in."""
    sim = _sim("two_state_1e", 36.0, [], 1200.0)
    sim.step({"loop.da_level.mode": "manual", "da_lcv.manual_cmd": 1.0})
    t_alarm, top = None, -9.0
    while sim.t < 600.0 and t_alarm is None:
        obs = sim.step()
        top = max(top, obs.values["da_level"])
        if any(aid == "DA_HI" for aid, _ in obs.alarms):
            t_alarm = sim.t
    print(f"\nDA_HI at {t_alarm} s; da_level reading reached {top:+.3f} m "
          f"(true {sim.last_aux.da_level_rel:+.3f} m)")
    assert t_alarm is not None
    assert top > 0.5


# ------------------------------------------------------------- deaerator top

def test_deaerator_overflow_law():
    """Nothing below the overflow lip; the configured capacity at the tank top;
    a weir law (head to the power 1.5) between."""
    sim = _sim("two_state_1e", 60.0, [], 10.0)
    da = sim.plant.deaerator
    p = da.p
    y = list(sim.y)
    rows = []
    for lvl, want in ((p.level_nominal, 0.0), (p.overflow_level, 0.0),
                      (0.5 * (p.overflow_level + p.height), p.overflow_capacity * 0.5 ** 1.5),
                      (p.height, p.overflow_capacity)):
        y[da.i_m] = da.rho * p.area * lvl
        got = da.m_overflow(da.level_abs(y))
        rows.append((lvl, round(got, 3)))
        assert got == pytest.approx(want, abs=1e-9)
    print(f"\ntank height {p.height} m, lip {p.overflow_level} m, capacity "
          f"{p.overflow_capacity} kg/s; (level m, overflow kg/s): {rows}")
    assert p.level_nominal + 0.5 < p.overflow_level < p.height   # above DA_HI, below the top


@pytest.mark.parametrize("fidelity", list(FIDELITIES))
@pytest.mark.parametrize("mw", [36.0, 66.0])
def test_deaerator_cannot_fill_past_its_top(fidelity, mw):
    """DA level valve wide open in manual with BOTH condensate pumps running:
    the largest fill rate the plant can produce. The level used to pass +6 m;
    now the excess overflows to the hotwell, which no longer drains.

    Energy: the overflow carries deaerator water (h_fw) to the condenser, and
    the heat above condensate enthalpy goes to the cooling water. That term is
    4 to 16 % of the firing rate here. The audit is a rate balance, so it is
    read late (2100-2400 s) and judged against the size of the term: within
    5 % of it. The two-state plant has settled by then and must also close to
    1e-3 outright; the Astrom-Bell drum's slow mode is still decaying (300 s
    window means in the study directory, results/vessel_bounds/overflow_energy.txt)."""
    sim = _sim(fidelity, mw, [], 3000.0)
    da = sim.plant.deaerator
    sim.step({"loop.da_level.mode": "manual", "da_lcv.manual_cmd": 1.0, "cp2.start": True})
    top_rel = da.p.height - da.p.level_nominal
    lvl_max, ovf_max, hw_min = -9.0, 0.0, 9.0
    resid = []
    while sim.t < 2400.0 - 0.5 * sim.dt and not sim.disc.plant_dead:
        sim.step()
        a = sim.last_aux
        lvl_max = max(lvl_max, a.da_level_rel)
        ovf_max = max(ovf_max, a.m_da_overflow)
        hw_min = min(hw_min, a.hw_level_rel)
        if sim.t > 2100.0:
            resid.append(sim.audit().energy_residual_frac)
    rep = sim.audit()
    mean = sum(resid) / len(resid)
    h_c = a.h_spill   # condensate enthalpy at the condenser pressure
    term = a.m_da_overflow * (da.h_fw - h_c) / a.q_fire
    print(f"\n{fidelity} {mw:.0f} MW: DA level max {lvl_max:+.3f} m (top {top_rel:+.2f}); overflow "
          f"max {ovf_max:.2f} kg/s, at end {a.m_da_overflow:.2f}; hotwell min {hw_min:+.3f} m; "
          f"mass drift {rep.mass_drift_frac:+.2e}; energy residual mean over 2100-2400 s "
          f"{mean:+.2e}, overflow heat / firing {term:.3f}; dead {sim.disc.plant_dead}; first_out "
          f"{[(round(t, 1), c) for t, c in sim.engine.first_out][:3]}")
    assert lvl_max < top_rel
    assert ovf_max > 1.0
    assert abs(rep.mass_drift_frac) < 1e-9
    assert term > 0.03
    assert abs(mean) < 0.05 * term
    if fidelity == "two_state_1e":
        assert abs(mean) < 1e-3
    assert not sim.disc.plant_dead
    assert not sim.engine.first_out
