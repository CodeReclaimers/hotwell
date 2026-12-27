"""T1 — steam property anchor checks (plan section 5.1) plus fit self-consistency."""
import math

import pytest

from hotwell import steam_properties as sp

T0_K = 273.15


def test_anchor_tsat_8mpa():
    t_c = sp.tsat(8.0e6) - T0_K
    print(f"Tsat(8 MPa) = {t_c:.2f} degC (anchor 295 +/- 1)")
    assert abs(t_c - 295.0) <= 1.0


def test_anchor_tsat_da_pressure():
    t_c = sp.tsat_lowp(0.15e6) - T0_K
    print(f"Tsat(0.15 MPa) = {t_c:.2f} degC (anchor 111.4 +/- 0.5)")
    assert abs(t_c - 111.4) <= 0.5


def test_anchor_hg_8mpa():
    hg = sp.h_g(8.0e6) / 1e3
    print(f"h_g(8 MPa) = {hg:.1f} kJ/kg (anchor 2758 +/- 15)")
    assert abs(hg - 2758.0) <= 15.0


def test_psat_roundtrip():
    """psat and tsat_lowp must be mutual inverses across the low range."""
    worst = 0.0
    for t_c in (35.0, 50.0, 75.0, 100.0, 111.4, 125.0, 145.0):
        t = t_c + T0_K
        back = sp.tsat_lowp(sp.psat(t))
        worst = max(worst, abs(back - t))
    print(f"psat/tsat_lowp roundtrip worst |dT| = {worst * 1e3:.2f} mK")
    assert worst < 0.15  # K


def test_condenser_point():
    """7 kPa condenser: Tsat approx 39 degC, h_f approx 163 kJ/kg."""
    t = sp.tsat_lowp(7.0e3)
    hf = sp.hf_t(t) / 1e3
    print(f"Tsat(7 kPa) = {t - T0_K:.2f} degC, h_f = {hf:.1f} kJ/kg")
    assert abs((t - T0_K) - 39.0) <= 0.8
    assert abs(hf - 163.4) <= 2.0


def test_two_phase_ordering():
    """Physical sanity across the drum range."""
    for p_mpa in (3.0, 5.0, 8.0, 11.0, 12.0):
        p = p_mpa * 1e6
        assert sp.v_g(p) > sp.v_f(p) > 0.0
        assert sp.h_g(p) > sp.h_f(p) > 0.0
        assert sp.u_g(p) > sp.u_f(p) > 0.0
    # v_g strictly decreasing with pressure
    vgs = [sp.v_g(p * 1e6) for p in (3, 4, 5, 6, 7, 8, 9, 10, 11, 12)]
    assert all(a > b for a, b in zip(vgs, vgs[1:], strict=False))


def test_fit_derivatives_match_finite_difference():
    """The emitted d/dp functions feed the drum Newton — verify against central FD."""
    funcs = [
        ("v_f", sp.v_f, sp.dv_f_dp),
        ("v_g", sp.v_g, sp.dv_g_dp),
        ("u_f", sp.u_f, sp.du_f_dp),
        ("u_g", sp.u_g, sp.du_g_dp),
    ]
    for p_mpa in (4.0, 6.0, 8.0, 10.0):
        p = p_mpa * 1e6
        dp = 1e3  # Pa
        for name, f, dfdp in funcs:
            fd = (f(p + dp) - f(p - dp)) / (2 * dp)
            an = dfdp(p)
            rel = abs(an - fd) / max(abs(fd), 1e-300)
            print(f"{name} at {p_mpa} MPa: analytic {an:.6e}, FD {fd:.6e}, rel {rel:.2e}")
            assert rel < 1e-5


def test_u_h_v_consistency():
    """u = h - p*v must hold for the independent fits (they were fit separately)."""
    worst = 0.0
    for p_mpa in (3.5, 6.0, 8.0, 11.5):
        p = p_mpa * 1e6
        for h, u, v in ((sp.h_f, sp.u_f, sp.v_f), (sp.h_g, sp.u_g, sp.v_g)):
            resid = abs(u(p) - (h(p) - p * v(p))) / abs(u(p))
            worst = max(worst, resid)
    print(f"u = h - p*v worst rel residual = {worst:.2e}")
    assert worst < 5e-4


def test_range_monotonicity_psat():
    ts = [30 + 5 * i + T0_K for i in range(25)]
    ps = [sp.psat(t) for t in ts]
    assert all(a < b for a, b in zip(ps, ps[1:], strict=False))
    assert math.isclose(sp.psat(100.0 + T0_K), 101.35e3, rel_tol=5e-3)


def test_combined_properties_are_bit_identical_to_the_single_ones():
    """sat_vh / sat_vu exist for speed only: every entry must equal the
    single-property function exactly, or the golden trajectories move."""
    vh = (sp.v_f, sp.v_g, sp.h_f, sp.h_g, sp.dv_f_dp, sp.dv_g_dp, sp.dh_f_dp,
          sp.dh_g_dp, sp.dtsat_dp)
    vu = (sp.v_f, sp.v_g, sp.u_f, sp.u_g, sp.dv_f_dp, sp.dv_g_dp, sp.du_f_dp,
          sp.du_g_dp)
    n = 20000
    bad = 0
    for i in range(n + 1):
        p = 3.0e6 + 9.0e6 * i / n
        bad += sp.sat_vh(p) != tuple(f(p) for f in vh)
        bad += sp.sat_vu(p) != tuple(f(p) for f in vu)
    print(f"{n + 1} pressures, 3-12 MPa: {bad} combined evaluations differ")
    assert bad == 0


# ----- Family C: 0.1-2.0 MPa (0.6 plan, item 2: reboiler) -------------------------

#: Published saturation values: p [MPa], T [degC], h_f, h_g [kJ/kg], v_g [m3/kg]
MID_ANCHORS = [
    (0.2, 120.21, 504.7, 2706.3, 0.88578),
    (0.6, 158.83, 670.4, 2756.2, 0.31560),
    (1.0, 179.88, 762.5, 2777.1, 0.19436),
    (2.0, 212.38, 908.5, 2798.3, 0.09959),
]
MID_FUNCS = ("tsat_mid", "h_f_mid", "h_g_mid", "v_f_mid", "v_g_mid")


def test_mid_range_matches_published_values():
    for p_mpa, t, hf, hg, vg in MID_ANCHORS:
        p = p_mpa * 1e6
        got = (sp.tsat_mid(p) - T0_K, sp.h_f_mid(p) / 1e3, sp.h_g_mid(p) / 1e3, sp.v_g_mid(p))
        print(f"{p_mpa} MPa: T {got[0]:.2f} ({t}), h_f {got[1]:.1f} ({hf}), "
              f"h_g {got[2]:.1f} ({hg}), v_g {got[3]:.5f} ({vg})")
        assert abs(got[0] - t) < 0.1
        for g, ref in zip(got[1:], (hf, hg, vg), strict=True):
            assert abs(g / ref - 1.0) < 1e-3


def test_mid_range_agrees_with_the_low_range_where_they_overlap():
    """0.101-0.476 MPa is covered by both; a drain passing between components
    that use different families must not gain or lose energy."""
    worst = [0.0] * 4
    n = 200
    for i in range(n + 1):
        p = 0.1014e6 + (0.4755e6 - 0.1014e6) * i / n
        t = sp.tsat_lowp(p)
        d = (abs(sp.tsat_mid(p) - t), abs(sp.h_f_mid(p) / sp.hf_t(t) - 1.0),
             abs(sp.h_g_mid(p) / sp.hg_t(t) - 1.0), abs(sp.v_f_mid(p) * sp.rho_f_t(t) - 1.0))
        worst = [max(a, b) for a, b in zip(worst, d, strict=True)]
    print(f"worst: T {worst[0] * 1e3:.1f} mK, h_f {worst[1]:.2e}, h_g {worst[2]:.2e}, "
          f"v_f {worst[3]:.2e}")
    assert worst[0] < 0.05
    assert max(worst[1:]) < 1e-3


def test_mid_range_obeys_clapeyron():
    """dp/dT = h_fg / (T v_fg): ties four of the five fits together physically."""
    worst = 0.0
    for i in range(39):
        p = 0.11e6 + 1.88e6 * i / 38
        dp = 1e-4 * p
        dtdp = (sp.tsat_mid(p + dp) - sp.tsat_mid(p - dp)) / (2.0 * dp)
        rhs = sp.tsat_mid(p) * (sp.v_g_mid(p) - sp.v_f_mid(p)) / (sp.h_g_mid(p) - sp.h_f_mid(p))
        worst = max(worst, abs(dtdp / rhs - 1.0))
    print(f"Clapeyron worst relative mismatch {worst:.2e}")
    assert worst < 5e-3


def test_mid_range_refuses_pressures_outside_it():
    """Out of range a polynomial gives a wrong number that looks reasonable:
    h_f(0.4 MPa) from the drum fit is 925 kJ/kg, where 605 is right."""
    for name in MID_FUNCS:
        f = getattr(sp, name)
        f(0.1e6)
        f(2.0e6)            # both ends are inside
        for bad in (0.0999e6, 2.001e6, 8.0e6, 0.0, -1.0, math.nan):
            with pytest.raises(ValueError, match=name):
                f(bad)
    print(f"{len(MID_FUNCS)} functions refuse 6 out-of-range pressures each")


# ----- Range checks of the drum and low-pressure families -------------------------

DRUM_FUNCS = ("tsat", "h_f", "h_g", "v_f", "v_g", "u_f", "u_g", "s_f", "s_g", "dtsat_dp",
              "dh_f_dp", "dh_g_dp", "dv_f_dp", "dv_g_dp", "du_f_dp", "du_g_dp", "sat_vh",
              "sat_vu")
TEMP_FUNCS = ("psat", "hf_t", "rho_f_t", "sf_t", "hg_t")


@pytest.mark.parametrize("names, inside, outside", [
    (DRUM_FUNCS, (3.0e6, 12.0e6), (2.999e6, 12.01e6, 0.4e6, 0.0, -1.0, math.nan)),
    (("tsat_lowp",), (4.2e3, 476.0e3), (4.19e3, 477.0e3, 0.0, -1.0, math.nan)),
    (TEMP_FUNCS, (303.15, 423.15), (302.0, 424.0, 0.0, -1.0, math.nan)),
], ids=["drum", "low-pressure", "temperature"])
def test_other_families_refuse_values_outside_their_range(names, inside, outside):
    for name in names:
        f = getattr(sp, name)
        for v in inside:
            f(v)
        for bad in outside:
            with pytest.raises(ValueError, match=f"^{name}: "):
                f(bad)
    print(f"{len(names)} functions refuse {len(outside)} values each")


def test_every_property_function_is_range_checked():
    """No formula can be added without a check: nan is outside every range."""
    names = [n for n, f in vars(sp).items()
             if callable(f) and not n.startswith("_") and f.__module__ == sp.__name__]
    assert set(names) == {*DRUM_FUNCS, *TEMP_FUNCS, *MID_FUNCS, "tsat_lowp"}
    for n in names:
        with pytest.raises(ValueError, match=f"^{n}: "):
            getattr(sp, n)(math.nan)


def test_low_range_limits_agree():
    """Any pressure tsat_lowp accepts gives a temperature the others accept, and
    the condenser's envelope limit is the same range."""
    from hotwell.plant import Plant
    for p in sp.P_LOW:
        t = sp.tsat_lowp(p)
        print(f"{p / 1e3:g} kPa -> {t:.3f} K")
        for n in TEMP_FUNCS:
            getattr(sp, n)(t)
    assert Plant.P_COND_FIT == sp.P_LOW
