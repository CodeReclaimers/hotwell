"""D1 — Astrom-Bell sub-surface steam closure with T_d = rho_s * V_sd0 / q_sd.

Row 4 of the AB model, rho_s/T_d * (V_sd0 - V_sd), becomes
q_sd * (1 - V_sd/V_sd0) with q_sd = steam flow through the water surface
(paper eq. 17), which in closed form is x / (2 - V_sd/V_sd0),
x = alpha_r * (q_dc + beta * (q_dc - q_r)). At every steady state q_sd equals
the steam leaving the drum (throttle + pegging + relief), which was the flow
used until 2026-12-20; after a turbine trip that outlet flow is zero while the
risers still deliver steam, and the old form let V_sd collapse to zero.
V_sd0 is the typed drum parameter (rule B); the design V_sd is derived. A
falling V_sd is slowed in a band below vsd_band_frac * V_sd0 so it never goes
negative.

Every test prints its measured values next to the expectation.
"""
import numpy as np
import pytest

from hotwell.plant import Plant, load_config
from hotwell.simulator import Simulator

LOADS = (36.0, 45.0, 60.0)


def _cfg(three_element: bool = True) -> dict:
    cfg = load_config()
    cfg["drum"]["model"] = "astrom_bell"
    cfg["control"]["drum_level"]["three_element"] = three_element
    return cfg


def _steady(load_mw: float, three_element: bool = True) -> Simulator:
    sim = Simulator(_cfg(three_element), seed=0)
    sim.initialize_steady_state(load_mw)
    return sim


@pytest.fixture(scope="module")
def steady_3e() -> dict[float, Simulator]:
    return {mw: _steady(mw, True) for mw in LOADS}


# ------------------------------------------------------------ steady states

@pytest.mark.parametrize("three_element", [True, False], ids=["3e", "1e"])
def test_steady_vsd_is_load_independent(three_element):
    vsd = {}
    for mw in LOADS:
        sim = _steady(mw, three_element)
        d = sim.plant.drum
        vsd[mw] = float(sim.y[d.i_vsd])
        print(f"AB {'3E' if three_element else '1E'} {mw:4.0f} MW: V_sd {vsd[mw]:.9f} m3 "
              f"(design vsd_nom {d.vsd_nom:.9f}), p {sim.y[d.i_p]:.1f} Pa")
    spread = max(vsd.values()) - min(vsd.values())
    print(f"spread over {LOADS} MW: {spread:.3e} m3 (limit 1e-6)")
    assert spread < 1e-6


def test_drum_inventory_larger_at_part_load(steady_3e):
    m = {mw: steady_3e[mw].plant.drum.mass(steady_3e[mw].y) for mw in LOADS}
    for mw in LOADS:
        print(f"AB 3E {mw:4.0f} MW: drum-circuit mass {m[mw]:.2f} kg")
    print(f"mass(36) - mass(60) = {m[36.0] - m[60.0]:+.2f} kg "
          f"(expected > 0; DESIGN T-D2 ~ +2182 kg; 0.4.1 closure ~ -1797 kg)")
    assert m[36.0] > m[60.0]


def test_steady_vsd_matches_analytic(steady_3e):
    """V_sd* = V_sd0 * (1 - (h_w - h_fw) * m_fw / (h_c * m_s)) at every load."""
    for mw in LOADS:
        sim = steady_3e[mw]
        d = sim.plant.drum
        aux = sim.last_aux
        _, _, _, hw, hs, _, _, _, _, _ = d._props(float(sim.y[d.i_p]))
        hc = hs - hw
        h_fw = sim.plant.deaerator.h_fw
        m_s = aux.m_throttle + aux.m_peg + aux.m_relief
        pred = d.vsd0 * (1.0 - (hw - h_fw) * aux.m_fw / (hc * m_s))
        got = float(sim.y[d.i_vsd])
        print(f"{mw:4.0f} MW: m_fw {aux.m_fw:.4f} m_s {m_s:.4f} kg/s, V_sd0 {d.vsd0:.6f}; "
              f"V_sd {got:.9f} analytic {pred:.9f} diff {got - pred:+.2e} m3")
        assert abs(got - pred) < 1e-6


def test_design_calibration_rule_b():
    """V_sd0 is typed (11.687949 m3 pre-scale); the design V_sd is derived and
    reproduces the 0.4.1 design value 4.6464 m3; implied T_d = rho_s V_sd0 / m_fw."""
    plant = Plant(_cfg())
    d = plant.drum
    p0, _, _, m_fw, _ = plant.design_point()
    _, _, rs, _, _, _, _, _, _, _ = d._props(p0)
    td = rs * d.vsd0 / m_fw
    print(f"vsd0 {d.vsd0:.6f} m3 (11.687949*0.968 = {11.687949 * 0.968:.6f}); "
          f"design V_sd {d.vsd_nom:.6f} m3 (0.4.1: 4.646400); implied T_d {td:.4f} s (5.5211)")
    assert d.vsd0 == pytest.approx(11.687949 * 0.968, abs=1e-9)
    assert d.vsd_nom == pytest.approx(4.6464, abs=1e-5)
    assert td == pytest.approx(5.5211, abs=1e-3)


def test_removed_keys_raise_with_migration_hint():
    for key, val in (("t_d", 12.0), ("vsd_nom", 4.8)):
        cfg = _cfg()
        cfg["drum"]["astrom_bell"][key] = val
        with pytest.raises(ValueError, match="vsd0") as ei:
            Plant(cfg)
        print(f"{key}: ValueError: {ei.value}")


# ------------------------------------------------- V_sd >= 0 when q_s collapses

def _casualty_min_vsd(action: dict, until: float = 120.0):
    sim = _steady(60.0, True)
    d = sim.plant.drum
    vmin, t_min = float(sim.y[d.i_vsd]), 0.0
    obs = sim.step(action)
    while True:
        v = float(sim.y[d.i_vsd])
        if v < vmin:
            vmin, t_min = v, sim.t
        if obs.envelope_exit is not None or obs.plant_dead or sim.t >= until - 0.5 * sim.dt:
            break
        obs = sim.step()
    return sim, vmin, t_min


@pytest.mark.parametrize(("name", "action"), [
    ("turbine_trip", {"trips.manual_turbine": True}),
    ("nonvital_shed", {"loads.nonvital.connect": False}),
], ids=["turbine_trip", "nonvital_shed"])
def test_vsd_never_negative_after_steam_loss(name, action):
    sim, vmin, t_min = _casualty_min_vsd(action)
    fo = "; ".join(f"{t:.2f}:{c}" for t, c in sim.engine.first_out)
    print(f"AB 3E 60 MW {name}: min V_sd {vmin:+.6f} m3 at {t_min:.2f} s; "
          f"end t {sim.t:.2f} s dead={sim.disc.plant_dead} "
          f"envelope_exit={sim.envelope_exit!r}; first-out {fo}")
    assert sim.envelope_exit is None
    assert vmin >= 0.0


# --------------------------------------------------------- band and cap (unit)

def _drum_rate(sim, vsd: float, m_s: float, band_frac=None, td_max="keep"):
    d = sim.plant.drum
    y = sim.y.copy()
    y[d.i_vsd] = vsd
    old = (d.vsd_band, d.td_max)
    if band_frac is not None:
        d.vsd_band = band_frac * d.vsd0
    if td_max != "keep":
        d.td_max = td_max
    try:
        out = d.outputs(y)
        ydot = np.zeros_like(y)
        aux = sim.last_aux
        d.derivatives(y, ydot, out, aux.q_fire, aux.m_fw, sim.plant.deaerator.h_fw, m_s)
    finally:
        d.vsd_band, d.td_max = old
    return float(ydot[d.i_vsd])


def test_band_scaling_drum_alone(steady_3e):
    sim = steady_3e[60.0]
    d = sim.plant.drum
    fb = d.vsd_band / d.vsd0
    tiny = 1e-300  # band width -> 0: scale factor 1 for any V_sd > 0 (the unscaled rate)
    at_edge = _drum_rate(sim, fb * d.vsd0, 0.0)
    at_edge_u = _drum_rate(sim, fb * d.vsd0, 0.0, band_frac=tiny)
    v1 = 0.01 * d.vsd0
    at_1 = _drum_rate(sim, v1, 0.0)
    at_1_u = _drum_rate(sim, v1, 0.0, band_frac=tiny)
    at_0 = _drum_rate(sim, 0.0, 0.0)
    rising = _drum_rate(sim, v1, 10.0 * sim.last_aux.m_fw)
    rising_u = _drum_rate(sim, v1, 10.0 * sim.last_aux.m_fw, band_frac=tiny)
    print(f"f_b {fb}; m_s = 0, rated feed: at f_b*V_sd0 {at_edge:+.6e} (unscaled {at_edge_u:+.6e}); "
          f"at 0.01 V_sd0 {at_1:+.6e} = {at_1 / at_1_u:.6f} x unscaled {at_1_u:+.6e} "
          f"(expect {0.01 / fb:.6f}); at 0 {at_0:+.3e}; rising case {rising:+.6e} vs {rising_u:+.6e}")
    assert at_edge_u < 0.0 and at_1_u < 0.0
    assert at_edge == at_edge_u
    assert at_1 == pytest.approx((0.01 / fb) * at_1_u, rel=1e-12)
    assert at_0 == 0.0
    assert rising_u > 0.0 and rising == rising_u


def test_td_max_cap_mechanism(steady_3e):
    """td_max bounds T_d from above: q = max(q_sd, rho_s*V_sd0/td_max). (Until
    2026-12-20 the uncapped flow was the outlet flow m_s, zero here; it is now
    the surface flow q_sd, so the cap adds only the excess of the floor over it.)"""
    sim = steady_3e[60.0]
    d = sim.plant.drum
    p = float(sim.y[d.i_p])
    _, _, rs, _, _, _, _, _, _, _ = d._props(p)
    vsd = 4.0
    base = _drum_rate(sim, vsd, 0.0, td_max=None)
    q_sd = d.q_surface
    huge = _drum_rate(sim, vsd, 0.0, td_max=1e300)
    td = 2.0
    capped = _drum_rate(sim, vsd, 0.0, td_max=td)
    q_floor = rs * d.vsd0 / td
    expect = (q_floor - q_sd) * (1.0 - vsd / d.vsd0) / rs
    print(f"default td_max {d.td_max!r}; m_s = 0: q_sd {q_sd:.3f} kg/s, floor at {td} s {q_floor:.3f} kg/s; "
          f"rate(None) {base:+.9e}, rate(1e300) {huge:+.9e}, "
          f"rate({td} s) - rate(None) {capped - base:+.9e} (expect (q_floor-q_sd)(1-s)/rho_s {expect:+.9e})")
    assert d.td_max is None
    assert huge == base
    assert q_floor > q_sd > 0.0
    assert capped - base == pytest.approx(expect, rel=1e-9)


# ------------------------------------------------- surface-flow residence time

def test_surface_flow_equals_outlet_flow_at_steady_state(steady_3e):
    """At equilibrium the steam through the water surface is the steam leaving
    the drum, so the change of flow leaves every steady state where it was."""
    for mw, sim in steady_3e.items():
        d = sim.plant.drum
        aux = sim.last_aux
        m_s = aux.m_throttle + aux.m_peg + aux.m_relief
        _drum_rate(sim, float(sim.y[d.i_vsd]), m_s)
        print(f"{mw:.0f} MW: steam leaving the drum {m_s:.6f} kg/s, surface flow {d.q_surface:.6f} kg/s "
              f"(ratio - 1 = {d.q_surface / m_s - 1.0:+.2e}); V_sd/V_sd0 {sim.y[d.i_vsd] / d.vsd0:.6f}")
        assert d.q_surface == pytest.approx(m_s, rel=1e-6)


@pytest.mark.parametrize("ratio", [0.05, 0.411, 1.0, 1.6, 1.9])
def test_surface_flow_closed_form(steady_3e, ratio):
    """q_sd = x / (2 - V_sd/V_sd0), x = alpha_r*(q_dc + beta*(q_dc - q_r)), with
    q_r from the riser mass balance and the pressure and quality rates of the
    same evaluation; the denominator is floored at SURFACE_DEN_MIN (the form is
    singular at V_sd = 2 V_sd0)."""
    sim = steady_3e[60.0]
    d = sim.plant.drum
    y = sim.y.copy()
    y[d.i_vsd] = ratio * d.vsd0
    ydot = np.zeros_like(y)
    aux = sim.last_aux
    d.derivatives(y, ydot, d.outputs(y), aux.q_fire, aux.m_fw, sim.plant.deaerator.h_fw, 0.0)
    p, ar = float(y[d.i_p]), float(y[d.i_ar])
    _, rw, rs, _, _, drw, drs, _, _, _ = d._props(p)
    _, av, dav_dp, dav_dar = d._void(ar, rw, rs, drw, drs)
    qdc = d._qdc(av, rw, rs)
    q_r = qdc - d.vr * ((av * drs + (1.0 - av) * drw + (rs - rw) * dav_dp) * ydot[d.i_p]
                        + (rs - rw) * dav_dar * ydot[d.i_ar])
    x = ar * (qdc + d.p.beta * (qdc - q_r))
    den = max(2.0 - ratio, d.SURFACE_DEN_MIN)
    print(f"V_sd/V_sd0 {ratio}: q_dc {qdc:.2f}, q_r {q_r:.2f}, x {x:.3f} kg/s, denominator {den:.3f}, "
          f"q_sd {d.q_surface:.4f} kg/s (expect {x / den:.4f})")
    assert x > 0.0
    assert d.q_surface == pytest.approx(x / den, rel=1e-12)
    assert (den == d.SURFACE_DEN_MIN) == (ratio == 1.9)


@pytest.mark.parametrize("mw", [36.0, 60.0, 66.0])
def test_bubbles_survive_a_load_rejection(mw, tmp_path):
    """The non-vital load block is shed: steam demand collapses but the bus is
    alive and the boiler is still firing, so the risers still deliver steam and
    the steam volume under the surface must not collapse. (A turbine trip was
    the first case used here; since the furnace trips on a dead bus it no longer
    has fire after the trip.) Low-low drum level trip moved out of the way
    (-9 m) to see 30 s of it. Required: V_sd keeps at least a tenth of its
    steady value and spends at most 5 steps inside the positivity band."""
    from hotwell import data
    src = data.read_text(data.protection_table_path())
    nolo = src.replace("id: DRUM_LVL_LOLO, signal: drum_level, op: lt, setpoint: -0.300",
                       "id: DRUM_LVL_LOLO, signal: drum_level, op: lt, setpoint: -9.000")
    assert nolo != src
    path = tmp_path / "protection_no_lolo.yaml"
    path.write_text(nolo)
    sim = Simulator(_cfg(True), seed=0, protection_path=path)
    sim.initialize_steady_state(mw)
    d = sim.plant.drum
    sim.step({"loads.nonvital.connect": False})
    vmin, lmin, band_steps = (9e9, 0.0), (9e9, 0.0), 0
    while sim.t < 30.0 - 0.5 * sim.dt:
        sim.step()
        v = float(sim.y[d.i_vsd])
        if v < vmin[0]:
            vmin = (v, sim.t)
        if sim.last_aux.drum_level_froth < lmin[0]:
            lmin = (sim.last_aux.drum_level_froth, sim.t)
        band_steps += v < d.vsd_band
    print(f"AB 3E {mw:.0f} MW non-vital load shed: min V_sd {vmin[0]:.3f} m3 at {vmin[1]:.2f} s "
          f"(band {d.vsd_band:.3f} m3, steps inside it {band_steps}); lowest level "
          f"{lmin[0]:+.3f} m at {lmin[1]:.2f} s; firing at end {sim.last_aux.q_fire / 1e6:.1f} MW; envelope {sim.envelope_exit!r}")
    assert sim.envelope_exit is None
    assert vmin[0] > 0.1 * d.vsd_nom
    assert band_steps <= 5


def test_envelope_reasons_for_vsd_and_vwd(steady_3e):
    sim = steady_3e[60.0]
    d = sim.plant.drum
    y = sim.y.copy()
    p = float(y[d.i_p])
    _, rw, rs, _, _, drw, drs, _, _, _ = d._props(p)
    _, av, _, _ = d._void(float(y[d.i_ar]), rw, rs, drw, drs)
    y1 = y.copy()
    y1[d.i_vsd] = -0.01
    r1 = d.envelope(y1)
    y2 = y.copy()
    y2[d.i_vsd] = 8.0
    y2[d.i_vwt] = d.vdc + (1.0 - av) * d.vr - 1.0   # V_wd = -1 m3, V_wd + V_sd = 7 m3
    r2 = d.envelope(y2)
    print(f"V_sd = -0.01: {r1!r}; V_wd = -1, V_sd = 8: {r2!r}; steady: {d.envelope(y)!r}")
    assert d.envelope(y) is None
    assert r1 == "sub-surface steam volume negative"
    assert r2 == "no liquid below the surface"


# ------------------------------------------------------ two_state untouched

# state hashes of the two_state plant: 60 MW, seed 0, action at the first step,
# run to 120 s or plant death. They were first computed on the unmodified 0.4.1
# tree (1077af5) and the D1 closure left them bit-identical; they were re-pinned
# once for the joint steady-state solve, which moves every initial state by
# about 2e-6 of span (step counts unchanged), and turbine_trip once more for
# exact timekeeping: the low-low level trip delay took one step too many, so
# the run is 742 steps where it was 743. Re-pinned again for the mid-band
# hotwell start (+0.14 m), and for the 16 m2 hotwell (start +0.07 m), step
# counts unchanged both times. turbine_trip re-pinned 2026-12-20: the furnace
# trips on the dead bus, so the plant is dead at the trip step (1 step, was 742).
# Both re-pinned 2026-12-22 for the pump path solver's convergence test (round-off
# level, see tests/test_golden_hashes.py), step counts unchanged.
TWO_STATE_PINS = {
    "turbine_trip": ({"trips.manual_turbine": True}, 1,
                     "1029c52cd56b5d8ec80cf842baf259668710792ebca5263b41d51bcdcaa23d9a"),
    "nonvital_shed": ({"loads.nonvital.connect": False}, 2400,
                      "8bae8a00168bbb2417781ac6c66886236cc313fcea55738a2420a1fa7ba6859a"),
}


@pytest.mark.parametrize("name", sorted(TWO_STATE_PINS))
def test_two_state_trajectories_unchanged(name):
    action, steps, h = TWO_STATE_PINS[name]
    cfg = load_config()
    cfg["drum"]["model"] = "two_state"
    sim = Simulator(cfg, seed=0)
    sim.initialize_steady_state(60.0)
    sim.step(action)
    while sim.t < 120.0 - 0.5 * sim.dt and not sim.disc.plant_dead and sim.envelope_exit is None:
        sim.step()
    n = round(sim.t / sim.dt)
    print(f"two_state_1e {name}: steps {n} (pinned {steps})\n  state  {sim.state_history_hash}\n"
          f"  pinned {h}")
    assert n == steps
    assert sim.state_history_hash == h
