"""Deaerator: fixed-pressure saturated feedwater reservoir with mass state.

The DA is held at fixed pressure p_da (phase-1 simplification); its liquid is
saturated at Tsat(p_da), which sets feedwater enthalpy and density. Pegging
(auxiliary) steam from the drum heats incoming condensate up to saturation —
computed algebraically from the DA inlet energy balance; this is what closes
the plant energy audit (see HANDOFF).
"""
from __future__ import annotations

from dataclasses import dataclass

from hotwell import steam_properties as sp
from hotwell.state import StateRegistry


@dataclass(frozen=True)
class DeaeratorParams:
    p_da: float           # operating pressure [Pa] (fixed)
    area: float           # tank waterplane area [m2]
    level_nominal: float  # normal level above tank bottom [m]
    z_da: float           # tank bottom elevation above feed pump suction [m]
    a_suction: float      # flow area of the FP suction downcomer below the tank [m2]
    height: float         # tank top above tank bottom [m]
    overflow_level: float     # overflow lip above tank bottom [m]
    overflow_capacity: float  # overflow flow with the level at the tank top [kg/s]


class Deaerator:
    """Feedwater reservoir; owns da.M."""

    def __init__(self, params: DeaeratorParams, reg: StateRegistry) -> None:
        self.p = params
        self.t_sat = sp.tsat_lowp(params.p_da)   # [K]
        self.h_fw = sp.hf_t(self.t_sat)          # feedwater enthalpy [J/kg]
        self.rho = sp.rho_f_t(self.t_sat)        # feedwater density [kg/m3]
        self.h_vent = sp.hg_t(self.t_sat)        # steam leaving by the vent [J/kg]
        self.i_m = reg.register("da.M", self.m_nominal(), "kg", 6.0e3)

    def m_nominal(self) -> float:
        """Inventory at normal level [kg]."""
        return self.rho * self.p.area * self.p.level_nominal

    def level_abs(self, y: list[float]) -> float:
        """Free-surface height above the tank bottom [m].

        With the tank empty (da.M < 0) the surface is in the feed pump suction
        downcomer, flow area a_suction: the static head on the pumps falls
        with every kilogram drawn, down to -z_da (downcomer drained to the pump
        inlet). A negative da.M is the water missing from the downcomer.
        """
        m = y[self.i_m]
        if m >= 0.0:
            return m / (self.rho * self.p.area)
        lvl = m / (self.rho * self.p.a_suction)
        return lvl if lvl > -self.p.z_da else -self.p.z_da

    def level_rel(self, y: list[float]) -> float:
        """Level relative to normal [m]."""
        return self.level_abs(y) - self.p.level_nominal

    def m_overflow(self, level_abs: float) -> float:
        """Overflow to the condenser hotwell [kg/s]: zero up to the lip, then a
        weir law, (head over the lip)^1.5, scaled to pass overflow_capacity
        with the level at the tank top. The line drains by pressure (the tank
        is at p_da, the condenser under vacuum), so it flows with every pump
        stopped."""
        head = level_abs - self.p.overflow_level
        if head <= 0.0:
            return 0.0
        return self.p.overflow_capacity \
            * (head / (self.p.height - self.p.overflow_level)) ** 1.5

    def m_pegging(self, m_cond_in: float, h_cond_in: float, p_drum: float,
                  h_g_drum: float) -> float:
        """Pegging steam flow [kg/s] that heats incoming condensate to saturation.

        m_peg = m_cond * (h_fw - h_cond) / (h_g(p_drum) - h_fw), drawn from the
        drum steam space; zero when there is no condensate inflow or no drum
        pressure to supply it.
        """
        if m_cond_in <= 0.0 or p_drum < 2.0 * self.p.p_da:
            return 0.0
        dh = h_g_drum - self.h_fw
        if dh <= 0.0:
            return 0.0
        return m_cond_in * (self.h_fw - h_cond_in) / dh

    def pegging_and_vent(self, m_cond_in: float, h_cond_in: float, m_drain: float,
                         h_drain: float, p_drum: float, h_g_drum: float) -> tuple[float, float]:
        """(pegging steam, vented steam) [kg/s] with hot drains returning.

        The drains bring part of the heat the condensate needs, so less pegging steam
        is drawn. When they bring more than it needs (the condensate has stopped), the
        surplus boils off at the fixed tank pressure and is vented to atmosphere.
        """
        need = (max(m_cond_in, 0.0) * (self.h_fw - h_cond_in)
                - m_drain * (h_drain - self.h_fw))               # [W]
        if need < 0.0:
            return 0.0, -need / (self.h_vent - self.h_fw)
        dh = h_g_drum - self.h_fw
        if p_drum < 2.0 * self.p.p_da or dh <= 0.0:
            return 0.0, 0.0
        return need / dh, 0.0

    def deriv(self, y: list[float], ydot: list[float], m_cond_in: float,
              m_peg: float, m_fw_out: float, m_overflow: float = 0.0) -> None:
        ydot[self.i_m] = m_cond_in + m_peg - m_fw_out
        if m_overflow != 0.0:   # skipped below the lip: bit-identical
            ydot[self.i_m] -= m_overflow
