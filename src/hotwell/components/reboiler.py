"""Optional reboiler: main steam boils separate water into heating steam
(docs/design/reboiler.md).

Configured by the top-level `reboiler:` section. Absent, or `enabled: false`, the
plant is unchanged, bit for bit.

    drum -> supply valve -> tubes (condensing) -> drain tank -> drain valve -> DA
                              | Q = UA (T_tube - T_shell)
    fixed feedwater -> shell (boiling) -> heating steam to the customer

Tube side, no stored steam (its time constant is a fraction of a second):
- The supply valve is choked (the tube side is always below 0.55 of drum
  pressure), so its flow is k_v * x * p_drum whatever the tube pressure is.
- The steam condenses and leaves as saturated water at the tube pressure:
  Q = m (h_g(p_drum) - h_f(p_tube)). With Q = UA dT this gives p_tube.
- The pressure-reducing station holds p_tube at or below `p_tube_max`: when the
  surface cannot condense the flow, the flow falls instead.
- The drain tank holds the condensate. Above `level_flood` it covers tubes, and UA
  falls to zero at the top, so a blocked drain stops the heat.
Shell side: constant water mass (the customer's feed follows the steam), one
stored-heat state, written as shell pressure:
    C dT_s/dt = Q + m_leak (h_f(p_tube) - h_f(p_shell)) - m_heat (h_g(p_shell) - h_feed)
Neglected: heat stored in the drains as their saturation temperature moves, heat
loss to the surroundings, superheat after throttling.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from math import isfinite, sqrt

from hotwell import steam_properties as sp
from hotwell.components.valves import Actuator, ActuatorParams
from hotwell.state import StateRegistry

G = 9.80665


@dataclass(frozen=True)
class ReboilerParams:
    enabled: bool
    q_design: float      # [W] heat to the customer at full demand
    t_balance: float     # [K] outdoor temperature where demand is zero
    t_coldest: float     # [K] outdoor temperature where demand is q_design
    t_outdoor: float     # [K] outdoor temperature unless the scenario gives one
    p_heat: float        # [Pa] heating steam pressure
    t_feed: float        # [K] customer's feedwater
    ua: float            # [W/K]
    c_shell: float       # [J/K] water and metal on the boiling side
    p_tube_max: float    # [Pa] limit of the pressure-reducing station
    p_heat_min: float    # [Pa] customer flow is zero here ...
    p_heat_full: float   # [Pa] ... and unrestricted above here
    x_design: float      # [-] supply valve position at q_design and design drum pressure
    valve_tau: float     # [s]
    valve_rate: float    # [1/s]
    area_tank: float     # [m2] drain tank
    level_nominal: float  # [m] above the tank bottom
    level_flood: float   # [m] tubes start to flood
    level_top: float     # [m] all tubes flooded
    z_lift: float        # [m] DA inlet above the tank bottom
    drain_capacity: float  # [kg/s] drain valve wide open at the design point

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError(f"reboiler.enabled must be true or false, got {self.enabled!r}")
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name == "enabled":
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v):
                raise ValueError(f"reboiler.{f.name} must be a finite number, got {v!r}")
            if not v > 0.0:
                raise ValueError(f"reboiler.{f.name} must be > 0, got {v!r}")
        lo, hi = sp.P_MID
        if not lo < self.p_heat_min < self.p_heat_full < self.p_heat < self.p_tube_max < hi:
            raise ValueError(
                f"reboiler: need {lo:.3g} < p_heat_min < p_heat_full < p_heat < p_tube_max < "
                f"{hi:.3g} Pa, got {self.p_heat_min!r}, {self.p_heat_full!r}, {self.p_heat!r}, "
                f"{self.p_tube_max!r}")
        if not self.level_nominal < self.level_flood < self.level_top:
            raise ValueError("reboiler: need level_nominal < level_flood < level_top, got "
                             f"{self.level_nominal!r}, {self.level_flood!r}, {self.level_top!r}")
        if not self.t_coldest < self.t_balance:
            raise ValueError("reboiler: need t_coldest < t_balance, got "
                             f"{self.t_coldest!r}, {self.t_balance!r}")
        if not self.x_design < 1.0:
            raise ValueError(f"reboiler.x_design must be < 1, got {self.x_design!r}")

    @classmethod
    def from_config(cls, d: dict) -> ReboilerParams:
        return cls(**d)


@dataclass(frozen=True)
class ReboilerFlows:
    m_steam: float   # [kg/s] main steam into the tubes
    q: float         # [W] heat through the tubes
    p_tube: float    # [Pa]
    m_drain: float   # [kg/s] to the deaerator
    h_drain: float   # [J/kg]
    m_leak: float    # [kg/s] tube leak into the shell: leaves the plant's cycle
    m_heat: float    # [kg/s] heating steam to the customer
    level: float     # [m] drain tank, above its bottom


class Reboiler:
    def __init__(self, params: ReboilerParams, reg: StateRegistry) -> None:
        self.p = params
        self.valve = Actuator("reboiler_valve",
                              ActuatorParams(params.valve_tau, params.valve_rate), reg, 0.0)
        self.i_p = reg.register("reboiler.p", params.p_heat, "Pa", 1.0e6)
        self.i_m = reg.register("reboiler.M", 1.0, "kg", 200.0)
        # fixed at finalize_design():
        self.k_v = self.cv_drain = self.k_leak = self.h_in_design = 0.0
        self.drain_x_design = 0.0

    # ------------------------------------------------------------------ design

    def finalize_design(self, p_drum: float, h_in: float, p_da: float) -> None:
        """Size the valves for q_design at design drum pressure."""
        p = self.p
        self.h_in_design = h_in
        p_t = self._tube_pressure_for(p.q_design, p.p_heat)
        m = p.q_design / (h_in - sp.h_f_mid(p_t))
        self.k_v = m / (p.x_design * p_drum)
        dp = self._drain_dp(p_t, p.level_nominal, p_da)
        if not dp > 0.0:
            raise ValueError("reboiler: the tube pressure cannot lift the drains to the "
                             f"deaerator (dp = {dp:.3g} Pa)")
        self.cv_drain = p.drain_capacity / sqrt(dp)
        self.drain_x_design = m / p.drain_capacity
        self.k_leak = 1.0 / sqrt(p_t - p.p_heat)

    def _tube_pressure_for(self, q: float, p_shell: float) -> float:
        """Tube pressure that passes q through the clean surface."""
        t = sp.tsat_mid(p_shell) + q / self.p.ua
        lo, hi = p_shell, self.p.p_tube_max
        if sp.tsat_mid(hi) < t:
            raise ValueError(f"reboiler: {q / 1e6:.3g} MW needs a tube pressure above p_tube_max")
        for _ in range(80):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if sp.tsat_mid(mid) < t else (lo, mid)
        return 0.5 * (lo + hi)

    def _drain_dp(self, p_tube: float, level: float, p_da: float) -> float:
        return p_tube - p_da - G * (self.p.z_lift - level) / sp.v_f_mid(p_tube)

    def mass_at(self, level: float) -> float:
        """Water in the drain tank [kg]; the density is that at the heating pressure,
        a fixed value, so the level does not move with tube pressure."""
        return self.p.area_tank * level / sp.v_f_mid(self.p.p_heat)

    def level(self, yl: list[float]) -> float:
        return yl[self.i_m] * sp.v_f_mid(self.p.p_heat) / self.p.area_tank

    # ------------------------------------------------------------------ flows

    def _tube_side(self, m_valve: float, h_in: float, p_shell: float,
                   ua: float) -> tuple[float, float, float]:
        """(steam flow, heat, tube pressure) for the flow the valve would pass."""
        p_max = self.p.p_tube_max
        if m_valve <= 0.0 or ua <= 0.0 or p_shell >= p_max:
            return 0.0, 0.0, p_shell
        t_s = sp.tsat_mid(p_shell)
        q_max = ua * (sp.tsat_mid(p_max) - t_s)
        dh_max = h_in - sp.h_f_mid(p_max)
        if m_valve * dh_max >= q_max:
            return q_max / dh_max, q_max, p_max
        # g(p) = UA (T(p) - T_s) - m (h_in - h_f(p)) rises with p: safeguarded secant
        lo, hi = p_shell, p_max
        g_lo, g_hi = -m_valve * (h_in - sp.h_f_mid(p_shell)), q_max - m_valve * dh_max
        p = lo - g_lo * (hi - lo) / (g_hi - g_lo)
        for _ in range(60):
            g = ua * (sp.tsat_mid(p) - t_s) - m_valve * (h_in - sp.h_f_mid(p))
            if g > 0.0:
                hi = p
            else:
                lo = p
            h = 1e-4 * p
            pp = p + h if p + h <= p_max else p - h
            gg = ua * (sp.tsat_mid(pp) - t_s) - m_valve * (h_in - sp.h_f_mid(pp))
            new = p - g * (pp - p) / (gg - g)
            if not lo <= new <= hi:
                new = 0.5 * (lo + hi)
            step, p = abs(new - p), new
            if step < 1e-10 * p_max:
                break
        return m_valve, m_valve * (h_in - sp.h_f_mid(p)), p

    def flows(self, yl: list[float], p_drum: float, h_in: float, p_da: float,
              q_demand: float, drain_x: float, ua_factor: float = 1.0,
              drain_factor: float = 1.0, leak_design: float = 0.0,
              t_feed: float | None = None, is_open: bool = True) -> ReboilerFlows:
        """Everything algebraic at this state. q_demand [W] is what the customer asks
        for; ua_factor, drain_factor and leak_design [kg/s at design] are faults;
        is_open: the supply trip valve, in series with the control valve."""
        p = self.p
        p_s = yl[self.i_p]
        lev = self.level(yl)
        dry = 1.0 - min(1.0, max(0.0, (lev - p.level_flood) / (p.level_top - p.level_flood)))
        x = min(1.0, max(0.0, yl[self.valve.i_x])) if is_open else 0.0
        m, q, p_t = self._tube_side(self.k_v * x * max(p_drum, 0.0), h_in, p_s,
                                    p.ua * ua_factor * dry)
        # a nearly empty tank passes less: no steam blows through
        wet = min(1.0, max(0.0, lev / (0.1 * p.level_nominal)))
        dp = self._drain_dp(p_t, lev, p_da)
        m_dr = (self.cv_drain * drain_factor * drain_x * sqrt(dp) * wet
                if dp > 0.0 and drain_x > 0.0 else 0.0)
        m_lk = (leak_design * self.k_leak * sqrt(p_t - p_s) * wet
                if leak_design > 0.0 and p_t > p_s else 0.0)
        ask = q_demand / (sp.h_g_mid(p_s) - sp.hf_t(p.t_feed if t_feed is None else t_feed))
        m_h = ask * min(1.0, max(0.0, (p_s - p.p_heat_min) / (p.p_heat_full - p.p_heat_min)))
        return ReboilerFlows(m, q, p_t, m_dr, sp.h_f_mid(p_t), m_lk, m_h, lev)

    def heat_out(self, yl: list[float], f: ReboilerFlows) -> float:
        """Heat carried away by the customer's steam [W]."""
        return f.m_heat * (sp.h_g_mid(yl[self.i_p]) - sp.hf_t(self.p.t_feed))

    def derivatives(self, yl: list[float], ydot: list[float], f: ReboilerFlows,
                    t_feed: float | None = None) -> None:
        """Shell pressure and drain tank mass (the valve is the caller's)."""
        p_s = yl[self.i_p]
        h_g, h_f, t = sp.h_g_mid(p_s), sp.h_f_mid(p_s), sp.tsat_mid(p_s)
        h_feed = sp.hf_t(self.p.t_feed if t_feed is None else t_feed)
        q_net = f.q + f.m_leak * (f.h_drain - h_f) - f.m_heat * (h_g - h_feed)
        # dp/dT on the saturation line (Clausius-Clapeyron)
        dpdt = (h_g - h_f) / (t * (sp.v_g_mid(p_s) - sp.v_f_mid(p_s)))
        ydot[self.i_p] = q_net / self.p.c_shell * dpdt
        ydot[self.i_m] = f.m_steam - f.m_drain - f.m_leak

    # ------------------------------------------------------------ steady state

    def steady_init(self, y, p_drum: float, h_in: float, p_da: float,
                    q: float) -> tuple[float, float]:
        """Equilibrium at duty q with nominal pressure and level: writes the states,
        returns (supply valve, drain valve) positions."""
        p_t = self._tube_pressure_for(q, self.p.p_heat) if q > 0.0 else self.p.p_heat
        m = q / (h_in - sp.h_f_mid(p_t))
        x = m / (self.k_v * p_drum)
        y[self.valve.i_x] = x
        y[self.i_p] = self.p.p_heat
        y[self.i_m] = self.mass_at(self.p.level_nominal)
        xd = m / (self.cv_drain * sqrt(self._drain_dp(p_t, self.p.level_nominal, p_da)))
        return x, xd

    def mass(self, yl: list[float]) -> float:
        return yl[self.i_m]

    def envelope(self, yl: list[float]) -> str | None:
        lo, hi = sp.P_MID
        if not lo <= yl[self.i_p] <= hi:
            return f"reboiler pressure outside the property fits ({yl[self.i_p]:.4g} Pa)"
        return None
