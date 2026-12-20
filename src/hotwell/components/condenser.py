"""Condenser (algebraic pressure) + hotwell inventory.

p_cond = p0 + p_load_slope * (m_exhaust / m_exh_rated) + air_ingress [Pa]
— mild monotone load dependence; air_ingress is a scenario-settable additive
term (default 0), the hook for the later condenser-air-leak casualty.
A hotwell filled above the lowest tube row covers condensing surface: the
load-dependent term is divided by the exposed fraction (see p_cond). Water
above the top of the bundle leaves the cycle through the atmospheric relief
on the hood (m_shell_spill), so the shell cannot fill.
Condensate leaves at Tsat(p_cond). Condenser heat duty (for the energy
audit): Q_cond = m_exhaust * (h_exhaust - h_f(p_cond)).
"""
from __future__ import annotations

from dataclasses import dataclass

from hotwell import steam_properties as sp
from hotwell.state import StateRegistry


@dataclass(frozen=True)
class CondenserParams:
    p0: float             # condenser pressure at zero exhaust [Pa]
    p_load_slope: float   # added pressure at rated exhaust [Pa]
    m_exh_rated: float    # rated exhaust flow [kg/s]
    a_hotwell: float      # hotwell waterplane area [m2]
    hw_level_nominal: float  # nominal hotwell depth above its bottom [m]
    z_hw: float           # hotwell bottom elevation above CP suction [m]
    a_suction: float      # flow area of the CP suction pipe below the hotwell [m2]
    tube_bottom: float    # lowest tube row above the hotwell bottom [m]
    bundle_height: float  # height of the tube bundle above tube_bottom [m]
    p_relief: float       # atmospheric relief: condenser pressure cannot exceed it [Pa]
    shell_height: float   # top of the shell (hood) above the hotwell bottom [m]
    relief_capacity: float  # water passed by the relief with the shell full [kg/s]
    hw_level_init: float  # level the plant starts at, relative to nominal [m]


class Condenser:
    """Algebraic condenser + hotwell mass state."""

    def __init__(self, params: CondenserParams, reg: StateRegistry) -> None:
        self.p = params
        self.i_m = reg.register("hotwell.M", 8.0e3, "kg", 6.0e3)
        #: condensate density at rated condenser pressure [kg/m3]; fixes the
        #: tube-flooding geometry in terms of hotwell mass (flooded_fraction).
        self.rho_ref = sp.rho_f_t(sp.tsat_lowp(params.p0 + params.p_load_slope))

    def flooded_fraction(self, y: list[float]) -> float:
        """Fraction of the tube bundle under water [-], 0..1: the hotwell
        surface above the lowest tube row, over the bundle height. Uses the
        fixed density rho_ref, so it is a function of hotwell mass alone (the
        level proper depends on the condenser pressure this fraction sets)."""
        over = y[self.i_m] / (self.rho_ref * self.p.a_hotwell) - self.p.tube_bottom
        if over <= 0.0:
            return 0.0
        f = over / self.p.bundle_height
        return f if f < 1.0 else 1.0

    def m_shell_spill(self, y: list[float]) -> float:
        """Water leaving the cycle through the atmospheric relief [kg/s]: zero
        up to the top of the tube bundle, relief_capacity with the shell full,
        1.5-power weir law on the depth above the bundle top. Same fixed
        density as flooded_fraction: a function of hotwell mass alone."""
        top = self.p.tube_bottom + self.p.bundle_height
        head = y[self.i_m] / (self.rho_ref * self.p.a_hotwell) - top
        if head <= 0.0:
            return 0.0
        return self.p.relief_capacity * (head / (self.p.shell_height - top)) ** 1.5

    def p_cond(self, m_exhaust: float, air_ingress: float,
               fouling_factor: float = 1.0, flooded: float = 0.0) -> float:
        """Condenser pressure [Pa]. `fouling_factor` (0.4.0 M5) scales the
        load-dependent term (tube fouling worsens heat transfer in proportion
        to duty); air ingress is additive. Load dependence separates the two.

        `flooded` (flooded_fraction): submerged tubes do not condense, so the
        exposed fraction 1 - f carries the whole duty and the load-dependent
        term grows as 1/(1 - f). The pressure is capped at p_relief (the
        atmospheric relief on the exhaust hood). Not evaluated when f = 0."""
        load = (self.p.p_load_slope * fouling_factor) \
            * (m_exhaust / self.p.m_exh_rated)
        if flooded <= 0.0:
            return self.p.p0 + load + air_ingress
        if load <= 0.0:
            p = self.p.p0 + air_ingress
        elif flooded >= 1.0:
            return self.p.p_relief
        else:
            p = self.p.p0 + load / (1.0 - flooded) + air_ingress
        return p if p < self.p.p_relief else self.p.p_relief

    def level_abs(self, y: list[float], rho: float) -> float:
        """Free-surface height above the hotwell bottom [m].

        With the hotwell empty (hotwell.M < 0) the surface is in the condensate
        pump suction pipe, flow area a_suction: the head on the pumps falls
        with every kilogram drawn, down to -z_hw (pipe drained to the pump
        inlet). A negative hotwell.M is the water missing from that pipe.
        """
        m = y[self.i_m]
        if m >= 0.0:
            return m / (rho * self.p.a_hotwell)
        lvl = m / (rho * self.p.a_suction)
        return lvl if lvl > -self.p.z_hw else -self.p.z_hw

    def level_rel(self, y: list[float], rho: float) -> float:
        """Hotwell level relative to nominal [m]."""
        return self.level_abs(y, rho) - self.p.hw_level_nominal

    def m_nominal(self, rho: float) -> float:
        """Hotwell inventory at nominal level [kg]."""
        return rho * self.p.a_hotwell * self.p.hw_level_nominal

    def m_init(self, rho: float) -> float:
        """Hotwell inventory at the starting level (nominal + hw_level_init) [kg]."""
        return rho * self.p.a_hotwell * (self.p.hw_level_nominal + self.p.hw_level_init)

    def deriv(self, y: list[float], ydot: list[float],
              m_exhaust: float, m_out: float, m_makeup: float = 0.0,
              m_spill: float = 0.0, m_da_overflow: float = 0.0,
              m_shell_spill: float = 0.0) -> None:
        ydot[self.i_m] = m_exhaust + m_makeup - m_out
        if m_spill != 0.0:   # hotwell spill to the CST (skipped when shut: bit-identical)
            ydot[self.i_m] -= m_spill
        if m_da_overflow != 0.0:   # deaerator overflow returns here
            ydot[self.i_m] += m_da_overflow
        if m_shell_spill != 0.0:   # out through the hood relief, leaves the cycle
            ydot[self.i_m] -= m_shell_spill

    @staticmethod
    def q_cond(m_exhaust: float, h_exhaust: float, p_cond: float,
               m_makeup: float = 0.0, h_makeup: float = 0.0,
               m_da_overflow: float = 0.0, h_da_overflow: float = 0.0) -> float:
        """Condenser heat duty [W] for the energy audit. 0.4.0 M5b: makeup is
        sprayed into the condenser and heated to Tsat(p_cond) by condensing
        steam, so the duty to cooling water falls by m_mu (h_c - h_mu)."""
        t_c = sp.tsat_lowp(p_cond)
        h_c = sp.hf_t(t_c)
        q = m_exhaust * (h_exhaust - h_c)
        if m_makeup != 0.0:
            q -= m_makeup * (h_c - h_makeup)
        if m_da_overflow != 0.0:
            # deaerator overflow arrives hotter than the condensate and gives
            # the difference up to the cooling water
            q += m_da_overflow * (h_da_overflow - h_c)
        return q
