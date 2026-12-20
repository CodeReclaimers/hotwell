"""Condenser (algebraic pressure) + hotwell inventory.

p_cond = p0 + p_load_slope * (m_exhaust / m_exh_rated) + air_ingress [Pa]
— mild monotone load dependence; air_ingress is a scenario-settable additive
term (default 0), the hook for the later condenser-air-leak casualty.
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
    hw_level_init: float  # level the plant starts at, relative to nominal [m]


class Condenser:
    """Algebraic condenser + hotwell mass state."""

    def __init__(self, params: CondenserParams, reg: StateRegistry) -> None:
        self.p = params
        self.i_m = reg.register("hotwell.M", 8.0e3, "kg", 6.0e3)

    def p_cond(self, m_exhaust: float, air_ingress: float,
               fouling_factor: float = 1.0) -> float:
        """Condenser pressure [Pa]. `fouling_factor` (0.4.0 M5) scales the
        load-dependent term (tube fouling worsens heat transfer in proportion
        to duty); air ingress is additive. Load dependence separates the two."""
        return self.p.p0 + (self.p.p_load_slope * fouling_factor) \
            * (m_exhaust / self.p.m_exh_rated) + air_ingress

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
              m_spill: float = 0.0, m_da_overflow: float = 0.0) -> None:
        ydot[self.i_m] = m_exhaust + m_makeup - m_out
        if m_spill != 0.0:   # hotwell spill to the CST (skipped when shut: bit-identical)
            ydot[self.i_m] -= m_spill
        if m_da_overflow != 0.0:   # deaerator overflow returns here
            ydot[self.i_m] += m_da_overflow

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
