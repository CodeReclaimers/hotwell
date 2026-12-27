#!/usr/bin/env python3
"""Generate src/hotwell/steam_properties.py from typed-in standard steam-table points.

Provenance
----------
Source data are standard saturated-steam table values (pressure table and
temperature table) as published in Moran/Shapiro and Cengel/Boles engineering
thermodynamics texts; both are tabulations of the IAPWS formulation to the
precision shown. Values were typed in below. Internal energies are derived as
u = h - p*v rather than transcribed, to reduce transcription-error surface.

0.4.0 (M2) adds entropies for the turbine's isentropic expansion: s_f is typed
in both families; s_g in the drum family is DERIVED as s_f + (h_g - h_f)/Tsat
(the exact Clausius relation s_fg = h_fg/T) instead of transcribed; h_g is
typed in the low-temperature family. The typed 0.4.0 values were audited
against an independent IAPWS-97 implementation (scripts/audit_steam_props.py,
needs the `iapws` package, which is NOT a dependency): worst relative error
s_f(p) 0.0083 %, s_f(T) 0.0204 %, h_g(T) 0.0028 %, derived s_g(p) 0.0254 %.
The generator also checks each typed s_f row against the integral
ds_f = (dh_f - v_f dp)/T along the saturation line, using only data already in
this file, as a transcription-error guard that needs no oracle.

CoolProp is deliberately NOT used and is not a dependency at generation or
run time.

Fit strategy
------------
- Family A — saturation vs pressure, 3–12 MPa (drum range), evaluated in
  z = ln(p / 8 MPa): Tsat, h_f, h_g, v_f as degree-4 polynomials in z; v_g as
  exp(poly(z)) for uniform relative accuracy; u_f, u_g derived from the h and
  v fits (u = h - p*v).
- Family B — saturation pressure vs temperature, 30–150 degC (condenser/NPSH
  range): ln(psat) as a degree-4 polynomial in T [K]; the inverse Tsat(p) over
  the same range as a degree-4 polynomial in ln(p); saturated-liquid h_f(T)
  and v_f(T) as degree-3 polynomials in T [K].
- 0.4.0: s_f(p), s_g(p) degree-4 in z (family A); s_f(T), h_g(T) degree-3 in
  T [K] (family B).
- 0.6 (reboiler): Family C — saturation vs pressure, 0.1–2.0 MPa, evaluated in
  z = ln(p / 0.5 MPa): Tsat, h_f, h_g, v_f and exp(poly) v_g, all degree 4. It
  is separate from A and B because widening either would change its
  coefficients, and with them every recorded trajectory. These functions raise
  ValueError outside the range.

Acceptance: max relative error against every source point must be <= 0.5%
(plan section 5.1); the achieved errors are written into the generated module
docstring and printed here.

Run:  python scripts/gen_steam_props.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

OUT_PATH = Path(__file__).resolve().parent.parent / "src" / "hotwell" / "steam_properties.py"

# --- Family A source points: saturation pressure table, 3–12 MPa -----------------
# p [MPa], Tsat [degC], v_f [m3/kg], v_g [m3/kg], h_f [kJ/kg], h_g [kJ/kg]
SAT_P_TABLE = [
    (3.0, 233.90, 0.001217, 0.06668, 1008.42, 2804.2),
    (3.5, 242.60, 0.001235, 0.05707, 1049.75, 2803.4),
    (4.0, 250.40, 0.001252, 0.04978, 1087.31, 2801.4),
    (4.5, 257.49, 0.001269, 0.04406, 1121.87, 2798.3),
    (5.0, 263.99, 0.001286, 0.03944, 1154.23, 2794.3),
    (6.0, 275.64, 0.001319, 0.03244, 1213.35, 2784.3),
    (7.0, 285.88, 0.001351, 0.02737, 1267.00, 2772.1),
    (8.0, 295.06, 0.001384, 0.02352, 1316.64, 2758.0),
    (9.0, 303.40, 0.001418, 0.02048, 1363.26, 2742.1),
    (10.0, 311.06, 0.001452, 0.018026, 1407.56, 2724.7),
    (11.0, 318.15, 0.001489, 0.015987, 1450.10, 2705.6),
    (12.0, 324.75, 0.001527, 0.014263, 1491.30, 2684.9),
]

# --- Family B source points: saturation temperature table, 30–150 degC -----------
# T [degC], psat [kPa]
PSAT_T_TABLE = [
    (30, 4.246), (35, 5.628), (40, 7.384), (45, 9.593), (50, 12.349),
    (55, 15.758), (60, 19.940), (65, 25.03), (70, 31.19), (75, 38.58),
    (80, 47.39), (85, 57.83), (90, 70.14), (95, 84.55), (100, 101.35),
    (105, 120.82), (110, 143.27), (115, 169.06), (120, 198.53), (125, 232.1),
    (130, 270.1), (135, 313.0), (140, 361.3), (145, 415.4), (150, 475.8),
]

# T [degC], h_f [kJ/kg]
HF_T_TABLE = [
    (30, 125.79), (35, 146.68), (40, 167.57), (45, 188.45), (50, 209.33),
    (55, 230.23), (60, 251.13), (65, 272.06), (70, 292.98), (75, 313.93),
    (80, 334.91), (85, 355.90), (90, 376.92), (95, 397.96), (100, 419.04),
    (105, 440.15), (110, 461.30), (115, 482.48), (120, 503.71), (125, 524.99),
    (130, 546.31), (135, 567.69), (140, 589.13), (145, 610.63), (150, 632.20),
]

# T [degC], v_f [m3/kg]
VF_T_TABLE = [
    (30, 0.001004), (40, 0.001008), (50, 0.001012), (60, 0.001017),
    (70, 0.001023), (80, 0.001029), (90, 0.001036), (100, 0.001044),
    (110, 0.001052), (120, 0.001060), (130, 0.001070), (140, 0.001080),
    (150, 0.001091),
]

# --- 0.4.0 entropy / vapor-enthalpy source points ----------------------------------
# Family A: p [MPa], s_f [kJ/(kg K)] — same pressures as SAT_P_TABLE, same order.
SF_P_TABLE = [
    (3.0, 2.6454), (3.5, 2.7253), (4.0, 2.7966), (4.5, 2.8612), (5.0, 2.9207),
    (6.0, 3.0275), (7.0, 3.1220), (8.0, 3.2077), (9.0, 3.2866), (10.0, 3.3603),
    (11.0, 3.4299), (12.0, 3.4964),
]

# Family B: T [degC], s_f [kJ/(kg K)] — same temperatures as HF_T_TABLE.
SF_T_TABLE = [
    (30, 0.4368), (35, 0.5051), (40, 0.5724), (45, 0.6386), (50, 0.7038),
    (55, 0.7680), (60, 0.8313), (65, 0.8937), (70, 0.9551), (75, 1.0158),
    (80, 1.0756), (85, 1.1346), (90, 1.1929), (95, 1.2504), (100, 1.3072),
    (105, 1.3634), (110, 1.4188), (115, 1.4737), (120, 1.5279), (125, 1.5816),
    (130, 1.6346), (135, 1.6872), (140, 1.7392), (145, 1.7908), (150, 1.8418),
]

# Family B: T [degC], h_g [kJ/kg]
HG_T_TABLE = [
    (30, 2555.6), (35, 2564.6), (40, 2573.5), (45, 2582.4), (50, 2591.3),
    (55, 2600.1), (60, 2608.8), (65, 2617.5), (70, 2626.1), (75, 2634.6),
    (80, 2643.0), (85, 2651.4), (90, 2659.6), (95, 2667.6), (100, 2675.6),
    (105, 2683.4), (110, 2691.1), (115, 2698.6), (120, 2706.0), (125, 2713.1),
    (130, 2720.1), (135, 2726.9), (140, 2733.5), (145, 2739.8), (150, 2745.9),
]

# --- Family C source points: saturation pressure table, 0.1–2.0 MPa ---------------
# p [MPa], Tsat [degC], v_f [m3/kg], v_g [m3/kg], h_f [kJ/kg], h_g [kJ/kg]
SAT_MID_TABLE = [
    (0.100, 99.61, 0.001043, 1.6941, 417.51, 2675.0),
    (0.125, 105.97, 0.001048, 1.3750, 444.36, 2684.9),
    (0.150, 111.35, 0.001053, 1.1594, 467.13, 2693.1),
    (0.175, 116.04, 0.001057, 1.0037, 487.01, 2700.2),
    (0.200, 120.21, 0.001061, 0.88578, 504.71, 2706.3),
    (0.250, 127.41, 0.001067, 0.71873, 535.35, 2716.5),
    (0.300, 133.52, 0.001073, 0.60582, 561.43, 2724.9),
    (0.350, 138.86, 0.001079, 0.52422, 584.26, 2732.0),
    (0.400, 143.61, 0.001084, 0.46242, 604.66, 2738.1),
    (0.500, 151.83, 0.001093, 0.37483, 640.09, 2748.1),
    (0.600, 158.83, 0.001101, 0.31560, 670.38, 2756.2),
    (0.700, 164.95, 0.001108, 0.27278, 697.00, 2762.8),
    (0.800, 170.41, 0.001115, 0.24035, 720.87, 2768.3),
    (0.900, 175.35, 0.001121, 0.21489, 742.56, 2773.0),
    (1.000, 179.88, 0.001127, 0.19436, 762.51, 2777.1),
    (1.100, 184.06, 0.001133, 0.17745, 781.03, 2780.7),
    (1.200, 187.96, 0.001138, 0.16326, 798.33, 2783.8),
    (1.300, 191.60, 0.001144, 0.15119, 814.59, 2786.5),
    (1.400, 195.04, 0.001149, 0.14078, 829.96, 2788.9),
    (1.500, 198.29, 0.001154, 0.13171, 844.55, 2791.0),
    (1.750, 205.72, 0.001166, 0.11344, 878.16, 2795.2),
    (2.000, 212.38, 0.001177, 0.09959, 908.47, 2798.3),
]

P_REF = 8.0e6  # Pa — center of the drum-range log variable
P_REF_MID = 0.5e6  # Pa — center of the mid-range log variable
P_LOW = (4.2e3, 476.0e3)  # Pa — range accepted by tsat_lowp
T_LOW = (302.9, 423.2)    # K — range accepted by the temperature family
T0_K = 273.15


def fit_report(name: str, coeffs: np.ndarray, xs: np.ndarray, ys: np.ndarray,
               transform=None) -> tuple[float, str]:
    """Max relative error of polynomial fit vs source points."""
    pred = np.polyval(coeffs, xs)
    if transform is not None:
        pred = transform(pred)
    rel = np.abs(pred - ys) / np.abs(ys)
    err = float(np.max(rel))
    return err, f"{name:12s} max rel err {err * 100:.4f}%"


def main() -> None:
    tbl = np.array(SAT_P_TABLE)
    p_pa = tbl[:, 0] * 1e6
    z = np.log(p_pa / P_REF)
    tsat_k = tbl[:, 1] + T0_K
    v_f = tbl[:, 2]
    v_g = tbl[:, 3]
    h_f = tbl[:, 4] * 1e3  # J/kg
    h_g = tbl[:, 5] * 1e3  # J/kg
    u_f = h_f - p_pa * v_f  # derived, J/kg
    u_g = h_g - p_pa * v_g  # derived, J/kg

    deg = 4
    c_tsat = np.polyfit(z, tsat_k, deg)
    c_hf = np.polyfit(z, h_f, deg)
    c_hg = np.polyfit(z, h_g, deg)
    c_vf = np.polyfit(z, v_f, deg)
    c_lnvg = np.polyfit(z, np.log(v_g), deg)
    c_uf = np.polyfit(z, u_f, deg)
    c_ug = np.polyfit(z, u_g, deg)

    reports = []
    errs = []
    for name, c, ys, tr in [
        ("tsat", c_tsat, tsat_k, None),
        ("h_f", c_hf, h_f, None),
        ("h_g", c_hg, h_g, None),
        ("v_f", c_vf, v_f, None),
        ("v_g(ln)", c_lnvg, v_g, np.exp),
        ("u_f", c_uf, u_f, None),
        ("u_g", c_ug, u_g, None),
    ]:
        e, r = fit_report(name, c, z, ys, tr)
        errs.append(e)
        reports.append(r)

    tb = np.array(PSAT_T_TABLE)
    t_k = tb[:, 0] + T0_K
    psat_pa = tb[:, 1] * 1e3
    c_lnpsat = np.polyfit(t_k, np.log(psat_pa), 4)
    e, r = fit_report("psat(ln)", c_lnpsat, t_k, psat_pa, np.exp)
    errs.append(e)
    reports.append(r)

    lnp = np.log(psat_pa)
    c_tsat_low = np.polyfit(lnp, t_k, 4)
    e, r = fit_report("tsat_lowp", c_tsat_low, lnp, t_k, None)
    errs.append(e)
    reports.append(r)

    hb = np.array(HF_T_TABLE)
    c_hf_t = np.polyfit(hb[:, 0] + T0_K, hb[:, 1] * 1e3, 3)
    e, r = fit_report("hf_T", c_hf_t, hb[:, 0] + T0_K, hb[:, 1] * 1e3, None)
    errs.append(e)
    reports.append(r)

    vb = np.array(VF_T_TABLE)
    c_vf_t = np.polyfit(vb[:, 0] + T0_K, vb[:, 1], 3)
    e, r = fit_report("vf_T", c_vf_t, vb[:, 0] + T0_K, vb[:, 1], None)
    errs.append(e)
    reports.append(r)

    # ---- 0.4.0 entropy fits -------------------------------------------------
    sfa = np.array(SF_P_TABLE)
    assert np.array_equal(sfa[:, 0], tbl[:, 0]), "SF_P_TABLE pressures != SAT_P_TABLE"
    s_f = sfa[:, 1] * 1e3                      # J/(kg K)
    s_g = s_f + (h_g - h_f) / tsat_k           # derived: s_fg = h_fg / T (exact)
    c_sf = np.polyfit(z, s_f, deg)
    c_sg = np.polyfit(z, s_g, deg)
    for name, c, ys in [("s_f", c_sf, s_f), ("s_g(deriv)", c_sg, s_g)]:
        e, r = fit_report(name, c, z, ys, None)
        errs.append(e)
        reports.append(r)

    sfb = np.array(SF_T_TABLE)
    assert np.array_equal(sfb[:, 0], hb[:, 0]), "SF_T_TABLE temps != HF_T_TABLE"
    c_sf_t = np.polyfit(sfb[:, 0] + T0_K, sfb[:, 1] * 1e3, 3)
    e, r = fit_report("sf_T", c_sf_t, sfb[:, 0] + T0_K, sfb[:, 1] * 1e3, None)
    errs.append(e)
    reports.append(r)

    hgb = np.array(HG_T_TABLE)
    c_hg_t = np.polyfit(hgb[:, 0] + T0_K, hgb[:, 1] * 1e3, 3)
    e, r = fit_report("hg_T", c_hg_t, hgb[:, 0] + T0_K, hgb[:, 1] * 1e3, None)
    errs.append(e)
    reports.append(r)

    # Transcription guard (no oracle): each consecutive pair of typed s_f rows
    # must match the trapezoid estimate of the integral of (dh_f - v_f dp)/T.
    # The quadrature error is far below the gate, so a typo in s_f
    # (or in the h_f/v_f it is checked against) shows up as a mismatch.
    def ds_check(t_k, hf, vf, p):
        dt = np.diff(t_k)
        est = (np.diff(hf) - 0.5 * (vf[1:] + vf[:-1]) * np.diff(p)) \
            / (0.5 * (t_k[1:] + t_k[:-1]))
        return est, dt
    est_a, _ = ds_check(tsat_k, h_f, v_f, p_pa)
    t_b = sfb[:, 0] + T0_K
    est_b, _ = ds_check(t_b, hb[:, 1] * 1e3, np.polyval(c_vf_t, t_b),
                        np.exp(np.polyval(c_lnpsat, t_b)))
    mis_a = np.max(np.abs(est_a - np.diff(s_f)) / np.abs(np.diff(s_f)))
    mis_b = np.max(np.abs(est_b - np.diff(sfb[:, 1] * 1e3)) / np.abs(np.diff(sfb[:, 1] * 1e3)))
    guard = (f"s_f row-step vs integral of (dh-v dp)/T: worst mismatch "
             f"family A {mis_a * 100:.3f}%, family B {mis_b * 100:.3f}% (gate 3%)")
    reports.append(guard)

    # ---- Family C: 0.1-2.0 MPa -----------------------------------------------
    mid = np.array(SAT_MID_TABLE)
    p_m = mid[:, 0] * 1e6
    z_m = np.log(p_m / P_REF_MID)
    t_m, vf_m, vg_m = mid[:, 1] + T0_K, mid[:, 2], mid[:, 3]
    hf_m, hg_m = mid[:, 4] * 1e3, mid[:, 5] * 1e3
    c_mid = {}
    for name, ys, tr in [("tsat_mid", t_m, None), ("h_f_mid", hf_m, None),
                         ("h_g_mid", hg_m, None), ("v_f_mid", vf_m, None),
                         ("v_g_mid(ln)", vg_m, np.exp)]:
        c = np.polyfit(z_m, ys if tr is None else np.log(ys), 4)
        c_mid[name] = c
        e, r = fit_report(name, c, z_m, ys, tr)
        errs.append(e)
        reports.append(r)
    # Transcription guard: each row step in ln p against the Clausius-Clapeyron
    # relation d(ln p)/dT = h_fg / (T v_fg p), trapezoid rule.
    slope = (hg_m - hf_m) / (t_m * (vg_m - vf_m) * p_m)
    mis_c = float(np.max(np.abs(0.5 * (slope[1:] + slope[:-1]) * np.diff(t_m)
                                / np.diff(np.log(p_m)) - 1.0)))
    reports.append(f"family C row-step vs Clausius-Clapeyron: worst mismatch "
                   f"{mis_c * 100:.3f}% (gate 1%)")

    report_text = "\n".join(reports)
    print(report_text)
    worst = max(errs)
    print(f"worst: {worst * 100:.4f}%  (limit 0.5%)")
    if worst > 0.005:
        print("FAIL: fit accuracy exceeds 0.5% limit", file=sys.stderr)
        sys.exit(1)
    if max(mis_a, mis_b) > 0.03:
        print("FAIL: typed s_f inconsistent with h_f/v_f (transcription?)",
              file=sys.stderr)
        sys.exit(1)

    if mis_c > 0.01:
        print("FAIL: family C rows break Clausius-Clapeyron (transcription?)",
              file=sys.stderr)
        sys.exit(1)

    def lit(coeffs: np.ndarray) -> str:
        body = "".join(f"    {c!r},\n" for c in coeffs.tolist())
        return "(\n" + body + ")"

    def dlit(coeffs: np.ndarray) -> str:
        return lit(np.polyder(coeffs))

    module = f'''"""Saturated steam properties as committed polynomial fits.

AUTO-GENERATED by scripts/gen_steam_props.py — DO NOT EDIT BY HAND.
Regenerate with:  python scripts/gen_steam_props.py

Provenance: standard saturated-steam table values (Moran/Shapiro, Cengel/Boles;
tabulations of the IAPWS formulation), typed into the generator script.
Internal energies derived as u = h - p*v from the tabulated h and v.

Validity ranges, all checked (a value outside raises ValueError):
- pressure family (drum): 3–12 MPa
- temperature family (condenser/deaerator/NPSH): 30–150 degC
  (303.15–423.15 K; psat 4.2–476 kPa)
- mid pressure family (`*_mid`, reboiler): 0.1–2.0 MPa

Units: SI throughout — p [Pa], T [K], h/u [J/kg], v [m3/kg], rho [kg/m3],
s [J/(kg K)].

Accuracy vs source points (max relative error, limit 0.5%):
{report_text}
"""
from __future__ import annotations

from math import exp, log

P_REF = {P_REF!r}  # Pa, center of drum-range log variable z = ln(p/P_REF)

_TSAT = {lit(c_tsat)}
_HF = {lit(c_hf)}
_HG = {lit(c_hg)}
_VF = {lit(c_vf)}
_LNVG = {lit(c_lnvg)}
_UF = {lit(c_uf)}
_UG = {lit(c_ug)}
_D_TSAT = {dlit(c_tsat)}
_D_HF = {dlit(c_hf)}
_D_HG = {dlit(c_hg)}
_D_VF = {dlit(c_vf)}
_D_LNVG = {dlit(c_lnvg)}
_D_UF = {dlit(c_uf)}
_D_UG = {dlit(c_ug)}
_SF = {lit(c_sf)}
_SG = {lit(c_sg)}

_LNPSAT = {lit(c_lnpsat)}
_TSAT_LOW = {lit(c_tsat_low)}
_HF_T = {lit(c_hf_t)}
_VF_T = {lit(c_vf_t)}
_SF_T = {lit(c_sf_t)}
_HG_T = {lit(c_hg_t)}

P_DRUM = ({float(p_pa[0])!r}, {float(p_pa[-1])!r})  # Pa, range of the drum family
P_LOW = {P_LOW!r}  # Pa, range of tsat_lowp
# K, range of the temperature family: a little beyond its points (303.15 to 423.15 K), so
# that every temperature tsat_lowp can return is accepted
T_LOW = {T_LOW!r}

P_REF_MID = {P_REF_MID!r}  # Pa, center of mid-range log variable
P_MID = ({float(p_m[0])!r}, {float(p_m[-1])!r})  # Pa, range of the mid family
_TSAT_MID = {lit(c_mid["tsat_mid"])}
_HF_MID = {lit(c_mid["h_f_mid"])}
_HG_MID = {lit(c_mid["h_g_mid"])}
_VF_MID = {lit(c_mid["v_f_mid"])}
_LNVG_MID = {lit(c_mid["v_g_mid(ln)"])}


def _horner(c: tuple, x: float) -> float:
    acc = 0.0
    for ci in c:
        acc = acc * x + ci
    return acc


def _outside(name: str, x: float, limits: tuple[float, float], unit: str) -> None:
    """Every function checks its range (nan fails too): outside it a polynomial
    gives a wrong number that looks reasonable."""
    raise ValueError(f"{{name}}: {{x:.6g}} {{unit}} is outside "
                     f"{{limits[0]:.6g}} to {{limits[1]:.6g}} {{unit}}")


# ----- Family A: saturation vs pressure, valid 3e6..12e6 Pa ---------------------

def tsat(p: float) -> float:
    """Saturation temperature [K] vs pressure [Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("tsat", p, P_DRUM, "Pa")
    return _horner(_TSAT, log(p / P_REF))


def h_f(p: float) -> float:
    """Sat. liquid enthalpy [J/kg] vs pressure [Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("h_f", p, P_DRUM, "Pa")
    return _horner(_HF, log(p / P_REF))


def h_g(p: float) -> float:
    """Sat. vapor enthalpy [J/kg] vs pressure [Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("h_g", p, P_DRUM, "Pa")
    return _horner(_HG, log(p / P_REF))


def v_f(p: float) -> float:
    """Sat. liquid specific volume [m3/kg] vs pressure [Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("v_f", p, P_DRUM, "Pa")
    return _horner(_VF, log(p / P_REF))


def v_g(p: float) -> float:
    """Sat. vapor specific volume [m3/kg] vs pressure [Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("v_g", p, P_DRUM, "Pa")
    return exp(_horner(_LNVG, log(p / P_REF)))


def u_f(p: float) -> float:
    """Sat. liquid internal energy [J/kg] vs pressure [Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("u_f", p, P_DRUM, "Pa")
    return _horner(_UF, log(p / P_REF))


def u_g(p: float) -> float:
    """Sat. vapor internal energy [J/kg] vs pressure [Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("u_g", p, P_DRUM, "Pa")
    return _horner(_UG, log(p / P_REF))


def s_f(p: float) -> float:
    """Sat. liquid entropy [J/(kg K)] vs pressure [Pa] (3–12 MPa). 0.4.0."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("s_f", p, P_DRUM, "Pa")
    return _horner(_SF, log(p / P_REF))


def s_g(p: float) -> float:
    """Sat. vapor entropy [J/(kg K)] vs pressure [Pa] (3–12 MPa). 0.4.0;
    fitted to s_f + h_fg/Tsat (Clausius), not to transcribed s_g."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("s_g", p, P_DRUM, "Pa")
    return _horner(_SG, log(p / P_REF))


# d/dp derivatives (chain rule through z = ln(p/P_REF): d/dp = (d/dz)/p)

def dtsat_dp(p: float) -> float:
    """d(Tsat)/dp [K/Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("dtsat_dp", p, P_DRUM, "Pa")
    return _horner(_D_TSAT, log(p / P_REF)) / p


def dh_f_dp(p: float) -> float:
    """d(h_f)/dp [J/kg/Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("dh_f_dp", p, P_DRUM, "Pa")
    return _horner(_D_HF, log(p / P_REF)) / p


def dh_g_dp(p: float) -> float:
    """d(h_g)/dp [J/kg/Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("dh_g_dp", p, P_DRUM, "Pa")
    return _horner(_D_HG, log(p / P_REF)) / p


def dv_f_dp(p: float) -> float:
    """d(v_f)/dp [m3/kg/Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("dv_f_dp", p, P_DRUM, "Pa")
    return _horner(_D_VF, log(p / P_REF)) / p


def dv_g_dp(p: float) -> float:
    """d(v_g)/dp [m3/kg/Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("dv_g_dp", p, P_DRUM, "Pa")
    z = log(p / P_REF)
    return exp(_horner(_LNVG, z)) * _horner(_D_LNVG, z) / p


def du_f_dp(p: float) -> float:
    """d(u_f)/dp [J/kg/Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("du_f_dp", p, P_DRUM, "Pa")
    return _horner(_D_UF, log(p / P_REF)) / p


def du_g_dp(p: float) -> float:
    """d(u_g)/dp [J/kg/Pa] (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("du_g_dp", p, P_DRUM, "Pa")
    return _horner(_D_UG, log(p / P_REF)) / p


# Several of the above at one pressure, for the drum models, which need them all
# in every derivative evaluation. One logarithm instead of one per property; the
# results are bit-identical to the single-property functions
# (tests/test_steam_properties.py).

def sat_vh(p: float) -> tuple[float, ...]:
    """(v_f, v_g, h_f, h_g, dv_f_dp, dv_g_dp, dh_f_dp, dh_g_dp, dtsat_dp) (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("sat_vh", p, P_DRUM, "Pa")
    z = log(p / P_REF)
    vg = exp(_horner(_LNVG, z))
    return (_horner(_VF, z), vg, _horner(_HF, z), _horner(_HG, z),
            _horner(_D_VF, z) / p, vg * _horner(_D_LNVG, z) / p,
            _horner(_D_HF, z) / p, _horner(_D_HG, z) / p, _horner(_D_TSAT, z) / p)


def sat_vu(p: float) -> tuple[float, ...]:
    """(v_f, v_g, u_f, u_g, dv_f_dp, dv_g_dp, du_f_dp, du_g_dp) (3–12 MPa)."""
    if not P_DRUM[0] <= p <= P_DRUM[1]:
        _outside("sat_vu", p, P_DRUM, "Pa")
    z = log(p / P_REF)
    vg = exp(_horner(_LNVG, z))
    return (_horner(_VF, z), vg, _horner(_UF, z), _horner(_UG, z),
            _horner(_D_VF, z) / p, vg * _horner(_D_LNVG, z) / p,
            _horner(_D_UF, z) / p, _horner(_D_UG, z) / p)


# ----- Family B: low-pressure saturation, valid 303.15..423.15 K ----------------

def psat(t: float) -> float:
    """Saturation pressure [Pa] vs temperature [K] (303.15–423.15 K)."""
    if not T_LOW[0] <= t <= T_LOW[1]:
        _outside("psat", t, T_LOW, "K")
    return exp(_horner(_LNPSAT, t))


def tsat_lowp(p: float) -> float:
    """Saturation temperature [K] vs pressure [Pa] (4.2–476 kPa)."""
    if not P_LOW[0] <= p <= P_LOW[1]:
        _outside("tsat_lowp", p, P_LOW, "Pa")
    return _horner(_TSAT_LOW, log(p))


def hf_t(t: float) -> float:
    """Sat. liquid enthalpy [J/kg] vs temperature [K] (303.15–423.15 K)."""
    if not T_LOW[0] <= t <= T_LOW[1]:
        _outside("hf_t", t, T_LOW, "K")
    return _horner(_HF_T, t)


def rho_f_t(t: float) -> float:
    """Sat. liquid density [kg/m3] vs temperature [K] (303.15–423.15 K)."""
    if not T_LOW[0] <= t <= T_LOW[1]:
        _outside("rho_f_t", t, T_LOW, "K")
    return 1.0 / _horner(_VF_T, t)


def sf_t(t: float) -> float:
    """Sat. liquid entropy [J/(kg K)] vs temperature [K] (303.15–423.15 K). 0.4.0."""
    if not T_LOW[0] <= t <= T_LOW[1]:
        _outside("sf_t", t, T_LOW, "K")
    return _horner(_SF_T, t)


def hg_t(t: float) -> float:
    """Sat. vapor enthalpy [J/kg] vs temperature [K] (303.15–423.15 K). 0.4.0."""
    if not T_LOW[0] <= t <= T_LOW[1]:
        _outside("hg_t", t, T_LOW, "K")
    return _horner(_HG_T, t)


# ----- Family C: saturation vs pressure, 0.1e6..2.0e6 Pa ------------------------

def _z_mid(p: float, name: str) -> float:
    if not P_MID[0] <= p <= P_MID[1]:
        _outside(name, p, P_MID, "Pa")
    return log(p / P_REF_MID)


def tsat_mid(p: float) -> float:
    """Saturation temperature [K] vs pressure [Pa] (0.1–2.0 MPa)."""
    return _horner(_TSAT_MID, _z_mid(p, "tsat_mid"))


def h_f_mid(p: float) -> float:
    """Sat. liquid enthalpy [J/kg] vs pressure [Pa] (0.1–2.0 MPa)."""
    return _horner(_HF_MID, _z_mid(p, "h_f_mid"))


def h_g_mid(p: float) -> float:
    """Sat. vapor enthalpy [J/kg] vs pressure [Pa] (0.1–2.0 MPa)."""
    return _horner(_HG_MID, _z_mid(p, "h_g_mid"))


def v_f_mid(p: float) -> float:
    """Sat. liquid specific volume [m3/kg] vs pressure [Pa] (0.1–2.0 MPa)."""
    return _horner(_VF_MID, _z_mid(p, "v_f_mid"))


def v_g_mid(p: float) -> float:
    """Sat. vapor specific volume [m3/kg] vs pressure [Pa] (0.1–2.0 MPa)."""
    return exp(_horner(_LNVG_MID, _z_mid(p, "v_g_mid")))
'''
    OUT_PATH.write_text(module)
    print(f"wrote {OUT_PATH}")


if __name__ == "__main__":
    main()
