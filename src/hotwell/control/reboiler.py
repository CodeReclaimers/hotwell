"""Reboiler controls (docs/design/reboiler.md), on sensed values.

- Heating pressure -> supply valve, PI. The output is then held at or below two
  limits, in automatic and in manual:
  - the operator's heat limit [W], turned into a steam flow with the heat each kg
    gives up at the sensed tube pressure, and into a valve position with the
    sensed drum pressure (the flow is proportional to position x drum pressure);
  - the low-pressure limiter: fully open above `p_start`, shut at `p_shut`, linear
    between. When the boiler cannot hold drum pressure, heat is cut before
    electricity.
- Drain tank level -> drain valve, PI, reverse-acting. The valve is direct, no lag.
- Heat demand from outdoor temperature: zero at the balance temperature, q_design at
  the coldest design temperature, linear between.
"""
from __future__ import annotations

from dataclasses import dataclass

from hotwell import steam_properties as sp
from hotwell.control.pid import PI, PIParams


@dataclass(frozen=True)
class LimiterParams:
    p_start: float   # [Pa] sensed drum pressure where the supply valve starts to be limited
    p_shut: float    # [Pa] and where it is held shut

    def __post_init__(self) -> None:
        if not 0.0 < self.p_shut < self.p_start:
            raise ValueError("control.reboiler_limiter: need 0 < p_shut < p_start, got "
                             f"{self.p_shut!r}, {self.p_start!r}")


class ReboilerController:
    def __init__(self, pressure: PIParams, p_heat: float, level: PIParams, level_sp: float,
                 limiter: LimiterParams, k_v: float, h_in: float) -> None:
        """k_v [kg/(s Pa)]: supply valve flow per position and drum pressure; h_in
        [J/kg]: main steam enthalpy, taken as constant."""
        self.pressure = PI(pressure, p_heat)
        self.level = PI(level, level_sp)
        self.limiter = limiter
        self._k_v, self._h_in = k_v, h_in
        self.reset()

    def reset(self) -> None:
        self.heat_limit = 15.0e6         # operator's limit [W]; the top of its range
        #: what holds the valve below the pressure controller's demand: "" when
        #: nothing does, else "drum_pressure" or "heat_limit"
        self.limited_by = ""

    def limiter_position(self, p_drum: float) -> float:
        lim = self.limiter
        x = (p_drum - lim.p_shut) / (lim.p_start - lim.p_shut)
        return min(1.0, max(0.0, x))

    def cap(self, p_drum: float, p_tube: float) -> tuple[float, str]:
        a = self.limiter_position(p_drum)
        lo, hi = sp.P_MID
        m = self.heat_limit / (self._h_in - sp.h_f_mid(min(hi, max(lo, p_tube))))
        b = m / (self._k_v * max(p_drum, 1.0e5))
        return (b, "heat_limit") if b < a else (a, "drum_pressure")

    def update(self, sensed: dict[str, float], dt: float,
               is_open: bool = True) -> tuple[float, float]:
        """(supply valve command, drain valve position). is_open: the supply trip
        valve; while it is shut the pressure controller waits at zero output."""
        pi = self.pressure
        if not is_open:
            self.limited_by = ""
            pi.integ = -pi.p.kp * (pi.sp - sensed["heating_pressure"])
            pi.output = 0.0
            return 0.0, self.level.update(sensed["reboiler_level"], dt)
        x = pi.update(sensed["heating_pressure"], dt)
        cap, why = self.cap(sensed["drum_pressure"], sensed["reboiler_tube_pressure"])
        self.limited_by = ""
        if x > cap:
            self.limited_by = why
            x = pi.output = cap
            if pi.mode == "auto":     # start again from the limit when it lifts
                e = pi.sp - sensed["heating_pressure"]
                pi.integ = min(pi.integ, cap - pi.p.kp * e)
        return x, self.level.update(sensed["reboiler_level"], dt)


def heat_demand(t_out: float, t_balance: float, t_coldest: float, q_design: float) -> float:
    """[W] at outdoor temperature t_out [K]."""
    return q_design * min(1.0, max(0.0, (t_balance - t_out) / (t_balance - t_coldest)))
