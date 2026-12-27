"""Optional steam drive of feed pump FP-2 (docs/design/steam-pump.md).

Configured by the top-level `steam_pump:` section. Absent, or `enabled: false`, FP-2
has an electric motor and the plant is unchanged, bit for bit.

    drum -> stop valve (open while the pump is in service) -> control valve -> turbine
         -> exhaust to the deaerator

Turbine:
- The control valve is choked (the exhaust is far below 0.55 of drum pressure), so
  its flow is k_v * x * p_drum.
- Expansion from the drum state to deaerator pressure. A single wheel's efficiency
  peaks at its best speed and falls to zero at standstill; its torque then falls in a
  straight line from twice the rated value at standstill:
      torque = m * w_rated * (2 - s) / omega_rated,    s = speed / rated speed
  so work per kg = w_rated * s * (2 - s), and w_rated = eta_drive * ideal work.
- What is not work leaves with the exhaust.
Shaft, in fractions of rated speed and rated torque:
      t_acc ds/dt = torque - idle s^2 - (1 - idle) P_water / (P_water,rated s) - friction s
The pump part has the shape used for the motors (`Plant._pump_motor_power`): a share
`idle` of rated power at zero flow. t_acc is the time from standstill to rated speed at
constant rated torque without load.
Neglected: heating of the feedwater by the pump, as for the electric pumps; steam
stored in the drive; warm-up of a cold turbine.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from math import isfinite

from hotwell import steam_properties as sp
from hotwell.components.valves import Actuator, ActuatorParams
from hotwell.state import StateRegistry


@dataclass(frozen=True)
class SteamPumpParams:
    enabled: bool
    eta_pump: float      # [-] shaft power to water power at rated flow
    eta_drive: float     # [-] of the ideal expansion, at rated speed
    x_design: float      # [-] control valve position at rated load and drum pressure
    t_acc: float         # [s]
    idle: float          # [-] share of rated shaft power at zero flow, rated speed
    friction: float      # [-] bearing torque at rated speed, share of rated
    valve_tau: float     # [s]
    valve_rate: float    # [1/s]

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError(f"steam_pump.enabled must be true or false, got {self.enabled!r}")
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name == "enabled":
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v):
                raise ValueError(f"steam_pump.{f.name} must be a finite number, got {v!r}")
            if not v > 0.0:
                raise ValueError(f"steam_pump.{f.name} must be > 0, got {v!r}")
        for name in ("eta_pump", "eta_drive", "x_design", "idle", "friction"):
            if not getattr(self, name) < 1.0:
                raise ValueError(f"steam_pump.{name} must be < 1, got {getattr(self, name)!r}")

    @classmethod
    def from_config(cls, d: dict) -> SteamPumpParams:
        return cls(**d)


@dataclass(frozen=True)
class DriveFlows:
    m_steam: float   # [kg/s] main steam to the drive
    power: float     # [W] work taken from the steam
    h_exh: float     # [J/kg] exhaust to the deaerator
    torque: float    # [-] of rated


class SteamDrive:
    """Owns the control valve; the speed state is the pump's own (`fp2.s`)."""

    def __init__(self, params: SteamPumpParams, reg: StateRegistry, i_s: int) -> None:
        self.p = params
        self.i_s = i_s
        self.valve = Actuator("fp2_valve",
                              ActuatorParams(params.valve_tau, params.valve_rate), reg, 0.0)
        # fixed at finalize_design():
        self.p_water = self.p_shaft = self.k_v = self.p_exh = 0.0

    def ideal_work(self, p_drum: float) -> float:
        """Constant-entropy expansion of the drum's steam to the deaerator [J/kg]."""
        t = sp.tsat_lowp(self.p_exh)
        h_f, h_g = sp.hf_t(t), sp.hg_t(t)
        x = (sp.s_g(p_drum) - sp.sf_t(t)) / ((h_g - h_f) / t)
        return sp.h_g(p_drum) - (h_f + x * (h_g - h_f))

    def finalize_design(self, p_water_rated: float, p_drum: float, p_da: float) -> None:
        """Size the valve to carry the rated pump at rated speed."""
        self.p_exh = p_da
        self.p_water = p_water_rated
        self.p_shaft = p_water_rated / self.p.eta_pump       # [W], pump alone
        m = self.p_shaft * (1.0 + self.p.friction) / (self.p.eta_drive * self.ideal_work(p_drum))
        self.k_v = m / (self.p.x_design * p_drum)

    def flows(self, yl: list[float], p_drum: float, h_in: float, is_open: bool,
              eta_factor: float = 1.0) -> DriveFlows:
        """eta_factor < 1: a worn drive."""
        x = min(1.0, max(0.0, yl[self.valve.i_x]))
        if not is_open or x <= 0.0:
            return DriveFlows(0.0, 0.0, h_in, 0.0)
        s = max(yl[self.i_s], 0.0)
        m = self.k_v * x * p_drum
        w = self.p.eta_drive * eta_factor * self.ideal_work(p_drum)
        torque = m * w * max(2.0 - s, 0.0) / self.p_shaft
        power = torque * s * self.p_shaft
        return DriveFlows(m, power, h_in - power / m, torque)

    def load_torque(self, s: float, p_water: float) -> float:
        """Pump and bearings [-]; p_water [W] is what the pump gives the water."""
        p = self.p
        pump = p.idle * s * s
        if p_water > 0.0:
            pump += (1.0 - p.idle) * p_water / (self.p_water * max(s, 0.05))
        return pump + p.friction * s

    def deriv(self, yl: list[float], ydot: list[float], f: DriveFlows, p_water: float) -> None:
        """Shaft speed (the valve is the caller's)."""
        ydot[self.i_s] = (f.torque - self.load_torque(yl[self.i_s], p_water)) / self.p.t_acc
